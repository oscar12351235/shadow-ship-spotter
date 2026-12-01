"""Image-chip ranker: a small CNN rescoring the radar peaks that the frozen v3 ranker keeps.

v3 orders peaks with 14 hand-made features; its validation workload stopped improving after
about 16 training acquisitions. This stage looks at the pixels instead. A pre-filter keeps the
peaks v3 scores at or above the cutoff that retains 97% of validation vessels. The CNN then
rescores 32 x 32 patches (320 m) around each of them. Training uses the 29 GRD training
acquisitions with v3's example weighting. The epoch, and any blend of the CNN's score with
v3's, are chosen on the 8 validation acquisitions, and both queue cutoffs are frozen there.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from ..data.download import file_hash
from ..data.storage import write_json
from .candidates import Scan, water_domain
from .cfar import associate

CHIP = 32
PREFILTER_RECALL = 0.97
BACKGROUND_PER_WINDOW = 3000
EPOCHS = 12
BATCH = 256
SEED = 4104
BLENDS = (0.0, 0.25, 0.5, 0.75)  # weight on v3's score; 0 is the CNN alone
V3 = "processed/ml-pilot/v3/candidate-grd/frozen-v3_many_acquisitions.json"
LOW = -1e6  # score for peaks outside the pre-filter: they enter a queue only after all others
MASSES = {"vessel": 0.50, "non_vessel": 0.10, "background": 0.40}
CHANNELS = (
    "VV dB, clipped to [-35, 5], (x + 15) / 10",
    "VH dB, clipped to [-40, 0], (x + 20) / 10",
    "VV dB minus patch median, / 10, clipped to [-1, 4]",
    "VH dB minus patch median, / 10, clipped to [-1, 4]",
    "searched water (WorldCover water, coastal margin, ocean fallback)",
)


def layers(window) -> tuple[np.ndarray, np.ndarray]:
    """Calibrated VV/VH dB and the searched-water mask of one pinned window."""
    vv, vh = window.sigma0()
    cover, fallback = window.water()
    _, search = water_domain(cover, fallback)
    return np.stack([vv, vh]), search


def chips(bands: np.ndarray, water: np.ndarray, rows, cols, size: int = CHIP) -> np.ndarray:
    """(n, 5, size, size) float16 patches centred on each peak; missing radar becomes 0."""
    half = size // 2
    rows, cols = np.asarray(rows, int), np.asarray(cols, int)
    pb = np.pad(bands, ((0, 0), (half, half), (half, half)), constant_values=np.nan)
    pw = np.pad(water, half)
    rr, cc = np.mgrid[-half : size - half, -half : size - half]
    out = np.empty((len(rows), 5, size, size), dtype=np.float16)
    for s in range(0, len(rows), 4096):
        r = rows[s : s + 4096, None, None] + rr + half
        c = cols[s : s + 4096, None, None] + cc + half
        vv, vh = pb[0][r, c], pb[1][r, c]
        med = [np.nanmedian(x, axis=(1, 2), keepdims=True) for x in (vv, vh)]
        block = np.stack(
            [
                (np.clip(vv, -35, 5) + 15) / 10,
                (np.clip(vh, -40, 0) + 20) / 10,
                np.clip((vv - med[0]) / 10, -1, 4),
                np.clip((vh - med[1]) / 10, -1, 4),
                pw[r, c].astype(np.float32),
            ],
            axis=1,
        )
        out[s : s + 4096] = np.nan_to_num(block, nan=0.0)
    return out


def network():
    from torch import nn

    def block(a, b):
        return [
            nn.Conv2d(a, b, 3, padding=1, bias=False),
            nn.BatchNorm2d(b),
            nn.ReLU(),
            nn.Conv2d(b, b, 3, padding=1, bias=False),
            nn.BatchNorm2d(b),
            nn.ReLU(),
        ]

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.features = nn.Sequential(
                *block(5, 16), nn.MaxPool2d(2), *block(16, 32), nn.MaxPool2d(2), *block(32, 64)
            )
            self.head = nn.Sequential(
                nn.Linear(128, 64), nn.ReLU(), nn.Dropout(0.2), nn.Linear(64, 1)
            )

        def forward(self, x):
            import torch

            f = self.features(x)
            return self.head(torch.cat([f.mean(dim=(2, 3)), f.amax(dim=(2, 3))], dim=1)).squeeze(1)

    return Net()


def examples(scan: Scan, cut: float, rng: np.random.Generator) -> pd.DataFrame:
    """Clean reviewed vessel and non-vessel peaks, plus pre-filtered unreviewed background.

    Same association rules as v3: within 50 m of the reviewed centre, and no reviewed centre of
    the other class within 200 m. Background lies at least 250 m from every annotation and passes
    the v3 pre-filter, so the CNN learns the hard cases it will see.
    """
    labels, peaks = scan.labels.copy(), scan.candidates.copy()
    associate(labels, peaks, 20.0)
    clean = peaks.loc[
        (peaks.distance_m <= 50) & peaks.outcome.isin(["matched_vessel", "reviewed_non_vessel"])
    ].copy()
    for own, other in (("matched_vessel", "non_vessel"), ("reviewed_non_vessel", "vessel")):
        idx = clean.index[clean.outcome == own]
        coords = labels.loc[labels.target == other, ["row", "col"]]
        if len(idx) and len(coords):
            dist, _ = cKDTree(coords).query(clean.loc[idx, ["row", "col"]])
            clean = clean.drop(idx[dist <= 20])
    clean["kind"] = clean.outcome.map(
        {"matched_vessel": "vessel", "reviewed_non_vessel": "non_vessel"}
    )
    distance, _ = cKDTree(labels[["row", "col"]]).query(peaks[["row", "col"]])
    pool = np.flatnonzero((distance > 25) & (peaks.review_score.to_numpy() >= cut))
    pick = rng.choice(pool, size=min(BACKGROUND_PER_WINDOW, len(pool)), replace=False)
    background = peaks.iloc[pick].copy()
    background["kind"] = "background"
    rows = pd.concat([clean, background])[["row", "col", "review_score", "kind"]]
    counts = rows.kind.value_counts()
    rows["weight"] = rows.kind.map(MASSES) / rows.kind.map(counts)
    rows["scene"] = scan.scene.alias
    return rows.reset_index(drop=True)


def cnn_logits(net, x: np.ndarray, batch: int = 2048) -> np.ndarray:
    import torch

    net.eval()
    out = []
    with torch.no_grad():
        for s in range(0, len(x), batch):
            out.append(net(torch.from_numpy(x[s : s + batch].astype(np.float32))).numpy())
    return np.concatenate(out) if out else np.zeros(0)


def blend_fields(candidates: pd.DataFrame, cnn: np.ndarray, kept: np.ndarray) -> pd.DataFrame:
    """Add one score column per blend weight; peaks outside the pre-filter score LOW."""
    out = candidates.copy()
    for a in BLENDS:
        score = np.full(len(out), LOW)
        score[kept] = a * out.review_score.to_numpy()[kept] + (1 - a) * cnn
        out[field(a)] = score
    return out


def field(a: float) -> str:
    return f"chip_blend_{int(round(a * 100)):03d}"


def run(data: Path, out: Path, online: bool = False) -> dict:
    import torch

    from .grd_review import (
        GrdWindow,
        Pool,
        acquisitions,
        freeze,
        load_pins,
        report,
        scans,
        selection_key,
        with_scores,
    )

    torch.manual_seed(SEED)
    torch.set_num_threads(8)
    torch.use_deterministic_algorithms(True)
    rng = np.random.default_rng(SEED)
    pins = load_pins(data)
    roles = acquisitions(pins)
    v3 = json.loads((data / V3).read_text())
    cache = data / "processed/ml-pilot/v3/grd-scans"
    every = roles["train"] + roles["validation"] + roles["test"] + roles["evaluated"]
    scored = {
        a: s
        for a, s in zip(
            every,
            with_scores(list(scans(data, pins, every, online, cache).values()), v3["priority"]),
            strict=True,
        )
    }
    val = [scored[a] for a in roles["validation"]]
    cut = Pool(val).points("review_score", recall_target=PREFILTER_RECALL)["recall"]["threshold"]

    # Training patches and pre-filtered evaluation patches, one window at a time.
    train_x, train_rows = [], []
    eval_x: dict[str, np.ndarray] = {}
    eval_kept: dict[str, np.ndarray] = {}
    for alias in every:
        bands, water = layers(GrdWindow(data, pins, alias, online))
        if alias in roles["train"]:
            rows = examples(scored[alias], cut, rng)
            train_x.append(chips(bands, water, rows.row, rows.col))
            train_rows.append(rows)
        else:
            c = scored[alias].candidates
            kept = np.flatnonzero(c.review_score.to_numpy() >= cut)
            eval_kept[alias] = kept
            eval_x[alias] = chips(bands, water, c.row.to_numpy()[kept], c.col.to_numpy()[kept])
    x = np.concatenate(train_x)
    meta = pd.concat(train_rows, ignore_index=True)
    y = torch.from_numpy((meta.kind == "vessel").to_numpy(np.float32))
    w = torch.from_numpy(meta.weight.to_numpy(np.float32))
    xt = torch.from_numpy(x.astype(np.float32))

    net = network()
    opt = torch.optim.AdamW(net.parameters(), lr=1e-3, weight_decay=1e-4)
    steps = EPOCHS * int(np.ceil(len(y) / BATCH))
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=2e-3, total_steps=steps)
    loss_fn = torch.nn.BCEWithLogitsLoss(reduction="none")
    log: list[dict[str, Any]] = []
    best: dict[str, Any] | None = None
    for epoch in range(1, EPOCHS + 1):
        net.train()
        total = 0.0
        for ids in torch.randperm(len(y)).split(BATCH):
            xb = xt[ids]
            if torch.rand(1).item() < 0.5:
                xb = xb.flip(3)
            if torch.rand(1).item() < 0.5:
                xb = xb.flip(2)
            loss = (loss_fn(net(xb), y[ids]) * w[ids]).sum() / w[ids].sum()
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            total += float(loss) * len(ids)
        cnn = {a: cnn_logits(net, eval_x[a]) for a in roles["validation"]}
        vscans = [
            Scan(
                scored[a].scene,
                blend_fields(scored[a].candidates, cnn[a], eval_kept[a]),
                scored[a].labels,
                scored[a].area,
            )
            for a in roles["validation"]
        ]
        pool = Pool(vscans)
        trials = {field(a): pool.points(field(a)) for a in BLENDS}
        key = min(trials.values(), key=selection_key)
        log.append(
            dict(
                epoch=epoch,
                train_loss=total / len(y),
                validation={
                    f: dict(
                        recall_queue_recall=t["recall"]["recall_all"],
                        recall_queue_additional_per_100km2=t["recall"][
                            "additional_reviews_per_100km2"
                        ],
                        budget_queue_recall=t["budget"]["recall_all"],
                    )
                    for f, t in trials.items()
                },
            )
        )
        if best is None or selection_key(key) < selection_key(best["key"]):
            state = {k: v.detach().clone() for k, v in net.state_dict().items()}
            best = dict(epoch=epoch, key=key, state=state, trials=trials)
    assert best is not None
    net.load_state_dict(best["state"])
    out.mkdir(parents=True, exist_ok=True)
    torch.save(best["state"], out / "chip_cnn.pt")
    weights_sha = file_hash(out / "chip_cnn.pt")

    # Freeze both queues on validation, choosing among v3 and every blend at the best epoch.
    v3_points = Pool(val).points("review_score")
    frozen = dict(
        model="chip_cnn_v1",
        **freeze([v3_points, *best["trials"].values()]),
        epoch=best["epoch"],
        prefilter=dict(field="review_score", cut=cut, validation_recall=PREFILTER_RECALL),
        blends=list(BLENDS),
        chip=dict(size=CHIP, channels=list(CHANNELS)),
        weights=dict(file="chip_cnn.pt", sha256=weights_sha),
        v3=dict(path=V3, sha256=file_hash(data / V3)),
        training=dict(
            acquisitions=roles["train"],
            examples={k: int(v) for k, v in meta.kind.value_counts().items()},
            seed=SEED,
            epochs=EPOCHS,
            torch=torch.__version__,
        ),
        validation_trials={
            "review_score": v3_points,
            **best["trials"],
        },
    )
    write_json(out / "frozen-chip.json", frozen)
    write_json(out / "training_log.json", log)

    # Score every held-out split with the frozen network; report v3 and the frozen chip queues.
    summary: dict[str, Any] = dict(
        frozen={k: frozen[k] for k in frozen if k.endswith(("field", "cut"))}
    )
    v3_spec = dict(
        recall_field=v3["recall_field"],
        recall_cut=v3["recall_cut"],
        budget_field=v3["budget_field"],
        budget_cut=v3["budget_cut"],
    )
    pure = dict(
        recall_field=field(0.0),
        budget_field=field(0.0),
        **{f"{q}_cut": best["trials"][field(0.0)][q]["threshold"] for q in ("recall", "budget")},
    )
    for split in ("validation", "test", "evaluated"):
        split_scans = []
        for a in roles[split]:
            logits = cnn_logits(net, eval_x[a])
            s = scored[a]
            split_scans.append(
                Scan(s.scene, blend_fields(s.candidates, logits, eval_kept[a]), s.labels, s.area)
            )
        pool = Pool(split_scans)
        summary[split] = dict(
            v3=report(pool, v3_spec),
            chip=report(pool, frozen),
            cnn_alone=report(pool, pure),
        )
    write_json(out / "summary.json", summary)
    curves(data, out, online)
    digest = hashlib.sha256(json.dumps(frozen, sort_keys=True, default=str).encode()).hexdigest()
    return dict(frozen_sha256=digest, epoch=best["epoch"], summary=summary)


CURVE_STYLE = {  # validated palette slots, fixed order; distinct line styles for print
    "review_score": ("v3: 14 peak features, gradient-boosted trees", "#2a78d6", (0, (1, 2))),
    "chip_blend_000": ("CNN on image patches alone", "#eb6834", (0, (5, 2))),
    "blend": ("Frozen chip ranker (CNN with v3)", "#1baf7a", "-"),
}


def curves(data: Path, out: Path, online: bool = False) -> dict:
    """Recall against workload on the validation and held-out pools, from the frozen weights."""
    import torch

    from .grd_review import GrdWindow, Pool, acquisitions, load_pins, scans, tradeoff, with_scores

    frozen = json.loads((out / "frozen-chip.json").read_text())
    if file_hash(out / frozen["weights"]["file"]) != frozen["weights"]["sha256"]:
        raise ValueError("chip CNN weights differ from the frozen model")
    net = network()
    net.load_state_dict(torch.load(out / frozen["weights"]["file"], weights_only=True))
    pins = load_pins(data)
    roles = acquisitions(pins)
    v3 = json.loads((data / V3).read_text())
    cut = frozen["prefilter"]["cut"]
    result: dict[str, Any] = {}
    for split in ("validation", "test"):
        cache = data / "processed/ml-pilot/v3/grd-scans"
        scored = with_scores(
            list(scans(data, pins, roles[split], online, cache).values()), v3["priority"]
        )
        split_scans = []
        for s in scored:
            kept = np.flatnonzero(s.candidates.review_score.to_numpy() >= cut)
            bands, water = layers(GrdWindow(data, pins, s.scene.alias, online))
            logits = cnn_logits(
                net, chips(bands, water, *s.candidates[["row", "col"]].to_numpy()[kept].T)
            )
            split_scans.append(
                Scan(s.scene, blend_fields(s.candidates, logits, kept), s.labels, s.area)
            )
        pool = Pool(split_scans)
        result[split] = {
            name: [
                (m["additional_reviews_per_100km2"], m["recall_all"])
                for m in tradeoff(pool, frozen["recall_field"] if name == "blend" else name)
            ]
            for name in CURVE_STYLE
        }
        result[split]["frozen"] = {
            q: Pool.combine(pool.per_scan(frozen[f"{q}_cut"], frozen[f"{q}_field"]))
            for q in ("recall", "budget")
        }
    write_json(out / "curves.json", result)
    curve_figure(result, out / "chip_ranking.png")
    return result


def curve_figure(result: dict, path: Path) -> None:
    from matplotlib.figure import Figure

    ink, muted, surface = "#0b0b0b", "#52514e", "#fcfcfb"
    fig = Figure(figsize=(11, 4.3), layout="constrained", facecolor=surface)
    axes = fig.subplots(1, 2, sharey=True)
    titles = {
        "validation": "Validation (8 acquisitions; used for selection)",
        "test": "Test (5 acquisitions; second look, no selection)",
    }
    for ax, split in zip(axes, ("validation", "test"), strict=True):
        ax.set_facecolor(surface)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color("#c9c8c2")
        ax.tick_params(colors=muted, labelsize=8)
        ax.grid(color="#e6e5e0", lw=0.6)
        ax.set_axisbelow(True)
        ax.axhline(0.9, color=muted, lw=0.8, ls="--")
        ax.axvline(5, color=muted, lw=0.8, ls="--")
        for name, (label, color, style) in CURVE_STYLE.items():
            pts = [(x, y) for x, y in result[split][name] if x > 0]
            ax.plot(*zip(*pts, strict=True), color=color, lw=2, ls=style, label=label)
        for q, marker in (("recall", "o"), ("budget", "s")):
            m = result[split]["frozen"][q]
            ax.plot(
                m["additional_reviews_per_100km2"],
                m["recall_all"],
                marker=marker,
                ms=8,
                color="#1baf7a",
                mec=surface,
                mew=2,
                ls="none",
            )
        ax.set_xscale("log")
        ax.set_xlim(1, 2000)
        ax.set_ylim(0, 1.02)
        ax.set_title(titles[split], color=ink, fontsize=9.5, loc="left")
        ax.set_xlabel("additional alerts per 100 km² of searched water", color=ink, fontsize=9)
        ax.text(300, 0.875, "90% recall", color=muted, fontsize=7.5)
        ax.text(5.3, 0.03, "5 alerts / 100 km²", color=muted, fontsize=7.5)
    axes[0].set_ylabel("share of reviewed vessels credited", color=ink, fontsize=9)
    axes[1].legend(loc="lower right", fontsize=7.5, frameon=False)
    fig.savefig(path, dpi=150, facecolor=surface)
