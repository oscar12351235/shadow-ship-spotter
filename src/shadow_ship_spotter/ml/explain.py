"""What drives the rankers, and how certain the public-test results are.

Everything here reuses the frozen models and the cached public-test scans (131 xView3 public
acquisitions never used for any choice). Nothing is retrained or re-tuned, so the test stays
untouched.

- ``bootstrap``: scene-level bootstrap. Acquisitions are resampled with replacement, the
  pooled metrics recomputed, and the 2.5th and 97.5th percentiles reported. All models share
  the same resamples, so differences between them are paired.
- ``feature_importance``: permutation importance of the v3 trees' 14 features, alone and in
  groups. A feature is shuffled among the candidates of each acquisition (so each image keeps
  its own distribution), every candidate is rescored, and the loss in ranking quality measured.
  The same is done for the two parts of the final chip ranker (CNN output and v3 score).
- ``cnn_sensitivity``: occlusion and channel ablation of the CNN on radar patches from 12 test
  acquisitions: which pixels and which input channels move its output.
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..data.catalog import Scene
from ..data.storage import write_json
from . import public_test
from .candidates import FEATURES, Scan

REPLICATES = 2000
SEED = 4104
BUDGET = 5.0
RECALLS = (0.80, 0.85, 0.90)
GRID = 400
MODELS = ("contrast", "v3", "cnn_alone", "chip")
LABEL = {
    "contrast": "Radar contrast only (benchmark rule)",
    "v3": "v3 trees on 14 features",
    "cnn_alone": "CNN on radar patches alone",
    "chip": "Chip ranker (0.75 CNN + 0.25 v3), frozen",
}
GROUPS = {
    "Contrast with the surrounding sea, VV": ["vv_point", "vv_patch"],
    "Contrast with the surrounding sea, VH": ["vh_point", "vh_patch"],
    "Brightness at the peak (dB)": ["vv_db", "vh_db"],
    "Local sea level (dB)": ["local_vv_db", "local_vh_db"],
    "Shape of the bright spot": ["bright_extent", "elongation", "signal_fraction"],
    "Water context": ["mapped_water", "water_fraction"],
    "Crowding (peaks within 200 m)": ["neighbours_200m"],
}
COLUMNS = ["row", "col", "score", *FEATURES, "review_score", "chip_blend_000", "chip_blend_025"]


def specs(data: Path) -> dict[str, dict]:
    from .chip_ranker import field

    frozen = {k: json.loads((data / v).read_text()) for k, v in public_test.FROZEN.items()}
    chip = frozen["chip"]
    return dict(
        contrast=frozen["contrast"],
        v3=frozen["v3"],
        chip=chip,
        cnn_alone=dict(
            recall_field=field(0.0),
            recall_cut=chip["validation_trials"][field(0.0)]["recall"]["threshold"],
            budget_field=field(0.0),
            budget_cut=chip["validation_trials"][field(0.0)]["budget"]["threshold"],
        ),
        _v3_priority=frozen["v3"]["priority"],
        _prefilter=chip["prefilter"],
    )


def load_scans(data: Path, columns: list[str] = COLUMNS) -> tuple[list[Scan], list[str]]:
    """The cached public-test scans (the same files ``public_test.run`` evaluated)."""
    pins = public_test.load_pins(data)
    public_test.scans(data, pins, False, 1)  # verifies the cache matches the frozen models
    cache = data / public_test.SCAN_CACHE
    out, regions = [], []
    for alias in sorted(pins["windows"]):
        meta = json.loads((cache / alias / "scan.json").read_text())
        out.append(
            Scan(
                Scene.model_validate(meta["scene"]),
                pd.read_parquet(cache / alias / "candidates.parquet", columns=columns),
                pd.read_parquet(cache / alias / "labels.parquet"),
                meta["area_km2"],
            )
        )
        regions.append(pins["windows"][alias]["region"])
    return out, regions


# ----------------------------------------------------------------------------- bootstrap


def _grid(pool, field: str, n: int = GRID) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    values = np.concatenate([s.candidates[field].to_numpy() for s in pool.scans])
    cuts = np.unique(np.quantile(values, 1 - np.geomspace(2e-5, 1, n)))[::-1]
    found = np.zeros((len(pool.scans), len(cuts)))
    cand = np.zeros_like(found)
    for j, t in enumerate(cuts):
        for i, p in enumerate(pool.per_scan(float(t), field)):
            found[i, j], cand[i, j] = p["found"], p["candidates"]
    return cuts, found, cand


def _curve(w, found, cand, vessels, area):
    w = np.atleast_2d(w)
    recall = (w @ found) / (w @ vessels)[:, None]
    alerts = 100 * (w @ (cand - found)) / (w @ area)[:, None]
    return recall, alerts


def _recall_at(recall, alerts, budget=BUDGET) -> float:
    ok = alerts <= budget
    if not ok.any():
        return 0.0
    j = int(np.flatnonzero(ok)[-1])
    if j + 1 < len(alerts) and alerts[j + 1] > alerts[j]:
        f = (budget - alerts[j]) / (alerts[j + 1] - alerts[j])
        return float(recall[j] + f * (recall[j + 1] - recall[j]))
    return float(recall[j])


def _alerts_at(recall, alerts, target) -> float:
    ok = recall >= target
    if not ok.any():
        return float("nan")
    j = int(np.flatnonzero(ok)[0])
    if j > 0 and recall[j] > recall[j - 1]:
        f = (target - recall[j - 1]) / (recall[j] - recall[j - 1])
        return float(alerts[j - 1] + f * (alerts[j] - alerts[j - 1]))
    return float(alerts[j])


def _interval(x: np.ndarray, point: float) -> dict:
    x = x[np.isfinite(x)]
    lo, hi = np.percentile(x, [2.5, 97.5]) if len(x) else (np.nan, np.nan)
    return dict(estimate=round(float(point), 4), ci95=[round(float(lo), 4), round(float(hi), 4)])


def bootstrap(scans: list[Scan], sp: dict, replicates: int = REPLICATES, seed: int = SEED) -> dict:
    from .grd_review import Pool

    pool = Pool(scans)
    n = len(scans)
    vessels = np.array([p["reviewed_vessels"] for p in pool.parts], float)
    area = np.array([p["area_km2"] for p in pool.parts], float)
    weights = np.random.default_rng(seed).multinomial(n, np.full(n, 1 / n), size=replicates)
    weights = weights.astype(float)
    ones = np.ones(n)
    draws: dict[str, dict[str, Any]] = {}
    points: dict[str, dict[str, Any]] = {}
    for m in MODELS:
        spec = sp[m]
        d: dict[str, Any] = {}
        pt: dict[str, Any] = {}
        for queue in ("recall", "budget"):
            parts = pool.per_scan(spec[f"{queue}_cut"], spec[f"{queue}_field"])
            f = np.array([p["found"] for p in parts], float)
            c = np.array([p["candidates"] for p in parts], float)
            for name, w in (("draw", weights), ("point", ones)):
                rec = (w @ f) / (w @ vessels)
                alr = 100 * (w @ (c - f)) / (w @ area)
                target = d if name == "draw" else pt
                target[f"{queue}_queue_recall"] = rec
                target[f"{queue}_queue_alerts_per_100km2"] = alr
        _, found, cand = _grid(pool, spec["recall_field"])
        for name, w in (("draw", weights), ("point", ones[None, :])):
            rec, alr = _curve(w, found, cand, vessels, area)
            rec, alr = np.atleast_2d(rec), np.atleast_2d(alr)
            r5 = np.array([_recall_at(r, a) for r, a in zip(rec, alr, strict=True)])
            target = d if name == "draw" else pt
            target["recall_at_5_alerts"] = r5 if name == "draw" else float(r5[0])
            for t in RECALLS:
                a = np.array([_alerts_at(r, al, t) for r, al in zip(rec, alr, strict=True)])
                target[f"alerts_at_{int(t * 100)}_recall"] = a if name == "draw" else float(a[0])
        draws[m], points[m] = d, pt
    metrics = {
        m: {k: _interval(np.asarray(draws[m][k]), points[m][k]) for k in draws[m]} for m in MODELS
    }
    paired: dict[str, Any] = {}
    for base in ("contrast", "v3"):
        key = f"chip_vs_{base}"
        diff = draws["chip"]["recall_at_5_alerts"] - draws[base]["recall_at_5_alerts"]
        paired[key] = dict(
            recall_at_5_alerts_gain=_interval(
                diff, points["chip"]["recall_at_5_alerts"] - points[base]["recall_at_5_alerts"]
            ),
            budget_queue_recall_gain=_interval(
                draws["chip"]["budget_queue_recall"] - draws[base]["budget_queue_recall"],
                points["chip"]["budget_queue_recall"] - points[base]["budget_queue_recall"],
            ),
            share_of_resamples_chip_better_at_5_alerts=round(float((diff > 0).mean()), 4),
        )
        for t in RECALLS:
            k = f"alerts_at_{int(t * 100)}_recall"
            ratio = draws[base][k] / draws["chip"][k]
            paired[key][f"{k}_ratio_{base}_over_chip"] = _interval(
                ratio, points[base][k] / points["chip"][k]
            )
            paired[key][f"share_of_resamples_chip_fewer_{k}"] = round(
                float(np.nanmean(draws["chip"][k] < draws[base][k])), 4
            )
    return dict(
        method=(
            f"scene-level bootstrap: {replicates} resamples of the {n} acquisitions with "
            "replacement; pooled metrics per resample; 2.5th-97.5th percentiles; all models "
            "evaluated on the same resamples (paired)"
        ),
        acquisitions=n,
        reviewed_vessels=int(vessels.sum()),
        searched_water_km2=round(float(area.sum())),
        metrics=metrics,
        paired=paired,
    )


# ----------------------------------------------------------------------- feature importance

_STATE: dict[str, Any] = {}


def _init(data: str) -> None:
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    _STATE["scans"], _ = load_scans(Path(data))
    _STATE["spec"] = specs(Path(data))


def _quality(scans: list[Scan], field: str) -> dict:
    from .grd_review import Pool

    p = Pool(scans).points(field, recall_target=0.85)
    rec = p["recall"]
    return dict(
        recall_at_5_alerts=float(p["budget"]["recall_all"]),
        alerts_at_85_recall=(
            float(rec["additional_reviews_per_100km2"]) if rec["recall_all"] >= 0.85 else None
        ),
    )


def _v3_job(args) -> dict:
    from .candidate_priority import scores

    name, features, seed = args
    model = _STATE["spec"]["_v3_priority"]
    rng = np.random.default_rng(seed)
    out = []
    for s in _STATE["scans"]:
        c = s.candidates
        x = c[model["features"]].copy()
        if features:
            idx = rng.permutation(len(c))
            for f in features:
                x[f] = x[f].to_numpy()[idx]
        frame = pd.DataFrame(dict(row=c.row.to_numpy(), col=c.col.to_numpy()))
        frame["s"] = scores(x, model) if len(c) else []
        out.append(Scan(s.scene, frame, s.labels, s.area))
    return dict(group=name, seed=seed, **_quality(out, "s"))


def feature_importance(data: Path, repeats: int = 3, workers: int = 6) -> dict:
    jobs: list[tuple[str, list[str], int]] = [("none", [], 0)]
    for f in FEATURES:
        jobs += [(f, [f], SEED + r) for r in range(repeats)]
    for g, fs in GROUPS.items():
        jobs += [(g, fs, SEED + 100 + r) for r in range(repeats)]
    with ProcessPoolExecutor(workers, initializer=_init, initargs=(str(data),)) as ex:
        results = list(ex.map(_v3_job, jobs))
    base = next(r for r in results if r["group"] == "none")

    def summarise(names):
        rows: dict[str, dict[str, Any]] = {}
        for g in names:
            rs = [r for r in results if r["group"] == g]
            drop = np.array([base["recall_at_5_alerts"] - r["recall_at_5_alerts"] for r in rs])
            extra = np.array(
                [
                    (r["alerts_at_85_recall"] or np.nan) - (base["alerts_at_85_recall"] or np.nan)
                    for r in rs
                ]
            )
            rows[g] = dict(
                recall_at_5_alerts_drop=round(float(drop.mean()), 4),
                recall_at_5_alerts_drop_sd=round(
                    float(drop.std(ddof=1)) if len(drop) > 1 else 0, 4
                ),
                alerts_at_85_recall_increase=(
                    None if np.isnan(extra).all() else round(float(np.nanmean(extra)), 2)
                ),
                repeats=len(rs),
            )
        return dict(sorted(rows.items(), key=lambda kv: -kv[1]["recall_at_5_alerts_drop"]))

    return dict(
        method=(
            "permutation importance on the 131 public-test acquisitions: each feature (or group) "
            f"shuffled among the candidates of each acquisition, {repeats} repeats, every "
            "candidate rescored with the frozen v3 trees; loss of recall at 5 additional alerts "
            "per 100 km² and extra alerts needed for 85% recall (hindsight cutoffs)"
        ),
        baseline=base,
        features=summarise(FEATURES),
        groups=summarise(list(GROUPS)),
    )


def blend_components(scans: list[Scan], sp: dict, repeats: int = 3) -> dict:
    """Shuffle the CNN output or the v3 score inside the frozen chip blend."""
    from .chip_ranker import LOW

    cut = sp["_prefilter"]["cut"]

    def rebuilt(shuffle: str | None, seed: int) -> list[Scan]:
        rng = np.random.default_rng(seed)
        out = []
        for s in scans:
            c = s.candidates
            v3, cnn = c.review_score.to_numpy(), c.chip_blend_000.to_numpy().copy()
            v3 = v3.copy()
            kept = np.flatnonzero(v3 >= cut)
            if shuffle == "cnn":
                cnn[kept] = cnn[kept][rng.permutation(len(kept))]
            elif shuffle == "v3":
                v3[kept] = v3[kept][rng.permutation(len(kept))]
            score = np.full(len(c), LOW)
            score[kept] = 0.25 * v3[kept] + 0.75 * cnn[kept]
            frame = pd.DataFrame(dict(row=c.row.to_numpy(), col=c.col.to_numpy(), s=score))
            out.append(Scan(s.scene, frame, s.labels, s.area))
        return out

    base = _quality(rebuilt(None, 0), "s")
    rows = {}
    for part, label in (("cnn", "CNN output (75% weight)"), ("v3", "v3 score (25% weight)")):
        rs = [_quality(rebuilt(part, SEED + r), "s") for r in range(repeats)]
        rows[label] = dict(
            recall_at_5_alerts=round(float(np.mean([r["recall_at_5_alerts"] for r in rs])), 4),
            recall_at_5_alerts_drop=round(
                float(np.mean([base["recall_at_5_alerts"] - r["recall_at_5_alerts"] for r in rs])),
                4,
            ),
        )
    return dict(
        method=(
            "each part of the frozen chip blend shuffled among the pre-filtered candidates of each "
            f"acquisition ({repeats} repeats); recall at 5 additional alerts per 100 km²"
        ),
        baseline=base,
        components=rows,
    )


# ------------------------------------------------------------------------- CNN sensitivity


def cnn_sensitivity(data: Path, scans: list[Scan], regions: list[str], sp: dict, per_region=4):
    """Occlusion maps and channel ablation of the frozen CNN on budget-queue patches."""
    import torch

    from .candidates import water_domain
    from .cfar import assign
    from .chip_ranker import CHIP, chips, cnn_logits, network

    chip = sp["chip"]
    net = network()
    weights = (data / public_test.FROZEN["chip"]).parent / chip["weights"]["file"]
    net.load_state_dict(torch.load(weights, weights_only=True, map_location="cpu"))
    pins = public_test.load_pins(data)
    chosen: list[int] = []
    for reg in sorted(set(regions)):
        idx = [i for i, r in enumerate(regions) if r == reg]
        chosen += idx[:: max(1, len(idx) // per_region)][:per_region]
    patches, kind = [], []
    for i in chosen:
        s = scans[i]
        c = s.candidates
        top = c[c[chip["budget_field"]] >= chip["budget_cut"]]
        if not len(top):
            continue
        lab = s.labels[s.labels.scored & s.labels.target.eq("vessel")]
        matches = assign(
            lab[["row", "col"]].to_numpy(float), top[["row", "col"]].to_numpy(float), 20.0
        )
        hit = np.zeros(len(top), bool)
        hit[[j for _, j, _ in matches]] = True
        win = public_test._window(data, pins, s.scene.alias, False)
        vv, vh = win.sigma0()
        cover, fallback = win.water()
        water = water_domain(cover, fallback)[1]
        x = chips(np.stack([vv, vh]), water, top.row.to_numpy(), top.col.to_numpy())
        patches.append(x)
        kind += ["vessel" if h else "alert" for h in hit]
    x = np.concatenate(patches).astype(np.float32)
    kind_a = np.array(kind)
    base = cnn_logits(net, x)

    def neutral(arr, channels):
        y = arr.copy()
        for ch in channels:
            if ch in (0, 1):
                y[:, ch] = np.median(arr[:, ch], axis=(1, 2), keepdims=True)
            elif ch in (2, 3):
                y[:, ch] = 0.0
            else:
                y[:, ch] = 1.0
        return y

    def auc(scores):
        v, a = scores[kind_a == "vessel"], scores[kind_a == "alert"]
        if not len(v) or not len(a):
            return float("nan")
        order = np.argsort(np.concatenate([v, a]))
        ranks = np.empty(len(order))
        ranks[order] = np.arange(1, len(order) + 1)
        return float((ranks[: len(v)].sum() - len(v) * (len(v) + 1) / 2) / (len(v) * len(a)))

    ablation = {}
    for name, chans in (
        ("VV channels (level and contrast)", [0, 2]),
        ("VH channels (level and contrast)", [1, 3]),
        ("Absolute levels (VV, VH dB)", [0, 1]),
        ("Contrast with the patch median (VV, VH)", [2, 3]),
        ("Searched-water mask", [4]),
    ):
        y = cnn_logits(net, neutral(x, chans))
        ablation[name] = dict(
            mean_logit_drop_vessels=round(float((base - y)[kind_a == "vessel"].mean()), 3),
            mean_logit_drop_alerts=round(float((base - y)[kind_a == "alert"].mean()), 3),
            auc_vessel_vs_alert=round(auc(y), 3),
        )
    # Occlusion: 4 x 4 blocks set to the patch's sea level in the four radar channels.
    step = 4
    maps = np.zeros((len(x), CHIP // step, CHIP // step), np.float32)
    for by in range(CHIP // step):
        for bx in range(CHIP // step):
            y = x.copy()
            sl = (
                slice(None),
                slice(None, 4),
                slice(by * step, (by + 1) * step),
                slice(bx * step, (bx + 1) * step),
            )
            block = neutral(x, [0, 1, 2, 3])
            y[sl] = block[sl]
            maps[:, by, bx] = base - cnn_logits(net, y)
    half = CHIP // step // 2
    centre = maps[:, half - 1 : half + 1, half - 1 : half + 1].sum(axis=(1, 2))
    share = centre / np.maximum(np.abs(maps).sum(axis=(1, 2)), 1e-6)
    return dict(
        method=(
            f"{len(x)} budget-queue patches from {len(chosen)} public-test acquisitions "
            f"({per_region} per region): {int((kind_a == 'vessel').sum())} matched to a reviewed "
            f"vessel, {int((kind_a == 'alert').sum())} matching none. Channels set to neutral "
            "values (patch median level, zero contrast, all water); occlusion of 4 x 4-pixel "
            "blocks (40 m) in the radar channels"
        ),
        patches=dict(vessel=int((kind_a == "vessel").sum()), alert=int((kind_a == "alert").sum())),
        auc_vessel_vs_alert=round(auc(base), 3),
        ablation=ablation,
        occlusion=dict(
            mean_map_vessels=maps[kind_a == "vessel"].mean(axis=0).round(4).tolist(),
            mean_map_alerts=maps[kind_a == "alert"].mean(axis=0).round(4).tolist(),
            centre_80m_share_of_effect_vessels=round(
                float(np.median(share[kind_a == "vessel"])), 3
            ),
        ),
        _examples=dict(x=x, maps=maps, kind=kind_a, logits=base),
    )


# ----------------------------------------------------------------------------- figures

INK, MUTED, GRID_C, SURFACE = "#0b0b0b", "#52514e", "#e6e5e0", "#fcfcfb"
# Same colours as the public-test curves (docs/figures/public_test.png).
COLORS = {"contrast": "#8d8c86", "v3": "#2a78d6", "cnn_alone": "#eb6834", "chip": "#1baf7a"}


def _axes(ax):
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#c9c8c2")
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.grid(color=GRID_C, lw=0.6, axis="x")
    ax.set_axisbelow(True)


def ci_figure(boot: dict, path: Path) -> None:
    from matplotlib.figure import Figure

    fig = Figure(figsize=(10, 3.6), layout="constrained", facecolor=SURFACE)
    a, b = fig.subplots(1, 2)
    for ax, key, title, fmt in (
        (a, "recall_at_5_alerts", "Recall at 5 additional alerts per 100 km²", "{:.0%}"),
        (b, "alerts_at_85_recall", "Additional alerts per 100 km² for 85% recall", "{:.0f}"),
    ):
        _axes(ax)
        for i, m in enumerate(MODELS):
            v = boot["metrics"][m][key]
            lo, hi = v["ci95"]
            ax.plot([lo, hi], [i, i], color=COLORS[m], lw=3, solid_capstyle="round")
            ax.plot(v["estimate"], i, "o", color=COLORS[m], ms=7, mec=SURFACE, mew=1.5)
            ax.text(hi, i + 0.28, fmt.format(v["estimate"]), color=INK, fontsize=8, ha="right")
        ax.set_yticks(range(len(MODELS)), [LABEL[m] for m in MODELS], fontsize=8, color=INK)
        ax.set_ylim(-0.6, len(MODELS) - 0.4)
        ax.set_title(title, fontsize=9.5, color=INK, loc="left")
        if key.startswith("alerts"):
            from matplotlib.ticker import NullLocator

            ax.set_xscale("log")
            ticks = [15, 25, 40, 60, 100, 160, 250]
            ax.set_xticks(ticks, [str(t) for t in ticks])
            ax.xaxis.set_minor_locator(NullLocator())
        else:
            from matplotlib.ticker import PercentFormatter

            ax.xaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
    b.set_yticks(range(len(MODELS)), [""] * len(MODELS))
    fig.suptitle(
        f"Public test, {boot['acquisitions']} untouched acquisitions: estimates and 95% bootstrap "
        "intervals (resampling acquisitions)",
        fontsize=9,
        color=MUTED,
        x=0.01,
        ha="left",
    )
    fig.savefig(path, dpi=160)


def importance_figure(imp: dict, blend: dict, path: Path) -> None:
    from matplotlib.figure import Figure

    fig = Figure(figsize=(10, 3.8), layout="constrained", facecolor=SURFACE)
    a, b = fig.subplots(1, 2, width_ratios=(1.4, 1))
    _axes(a)
    rows = list(imp["groups"].items())[::-1]
    y = np.arange(len(rows))
    vals = [100 * r["recall_at_5_alerts_drop"] for _, r in rows]
    errs = [100 * r["recall_at_5_alerts_drop_sd"] for _, r in rows]
    a.barh(y, vals, xerr=errs, color=COLORS["v3"], height=0.55, error_kw=dict(ecolor=MUTED, lw=1))
    for yi, v in zip(y, vals, strict=True):
        a.text(max(v, 0) + 0.8, yi, f"{v:.1f}", va="center", fontsize=8, color=INK)
    a.set_yticks(y, [g for g, _ in rows], fontsize=8, color=INK)
    a.axvline(0, color="#c9c8c2", lw=0.8)
    a.set_title(
        "v3 trees: recall points lost (at 5 alerts / 100 km²) when a group is shuffled",
        fontsize=9,
        color=INK,
        loc="left",
    )
    _axes(b)
    comp = list(blend["components"].items())
    yb = np.arange(len(comp))
    vb = [100 * r["recall_at_5_alerts_drop"] for _, r in comp]
    b.barh(yb, vb, color=COLORS["chip"], height=0.5)
    for yi, v in zip(yb, vb, strict=True):
        b.text(v + 0.8, yi, f"{v:.1f}", va="center", fontsize=8, color=INK)
    b.set_yticks(yb, [c for c, _ in comp], fontsize=8, color=INK)
    b.set_title("Chip ranker: recall points lost", fontsize=9, color=INK, loc="left")
    fig.savefig(path, dpi=160)


def occlusion_figure(cnn: dict, path: Path) -> None:
    from matplotlib.figure import Figure

    ex = cnn["_examples"]
    x, maps, kind, logits = ex["x"], ex["maps"], ex["kind"], ex["logits"]
    fig = Figure(figsize=(10, 4.2), layout="constrained", facecolor=SURFACE)
    axes = fig.subplots(2, 4)
    mv = np.array(cnn["occlusion"]["mean_map_vessels"])
    ma = np.array(cnn["occlusion"]["mean_map_alerts"])
    lim = float(max(np.abs(mv).max(), np.abs(ma).max()))
    for ax, m, title in (
        (axes[0, 0], mv, "Mean effect, vessels"),
        (axes[1, 0], ma, "Mean effect, false alerts"),
    ):
        ax.imshow(m, cmap="RdBu_r", vmin=-lim, vmax=lim, extent=(-160, 160, 160, -160))
        ax.set_title(title, fontsize=8.5, color=INK)
        ax.tick_params(labelsize=6, colors=MUTED)
    picks = []
    vessels, alerts = np.flatnonzero(kind == "vessel"), np.flatnonzero(kind == "alert")
    if len(vessels):
        picks.append(("vessel", vessels[np.argmax(logits[vessels])]))
    if len(alerts):
        picks.append(("alert", alerts[np.argmax(logits[alerts])]))
        picks.append(("alert", alerts[np.argsort(logits[alerts])[len(alerts) // 2]]))
    for col, (k, i) in enumerate(picks[:3], start=1):
        for row, (img, cmap, ttl) in enumerate(
            (
                (x[i, 0], "gray", f"{'Vessel' if k == 'vessel' else 'False alert'}: VV patch"),
                (maps[i], "RdBu_r", "Occlusion effect"),
            )
        ):
            ax = axes[row, col]
            if row == 0:
                ax.imshow(img, cmap=cmap, extent=(-160, 160, 160, -160))
            else:
                v = float(np.abs(img).max()) or 1.0
                ax.imshow(img, cmap=cmap, vmin=-v, vmax=v, extent=(-160, 160, 160, -160))
            ax.set_title(ttl, fontsize=8.5, color=INK)
            ax.tick_params(labelsize=6, colors=MUTED)
    fig.suptitle(
        "CNN occlusion: drop in the CNN's output when a 40 m block is replaced by the patch's sea "
        "level (red = the block supports 'vessel'); axes in metres from the peak",
        fontsize=8.5,
        color=MUTED,
        x=0.01,
        ha="left",
    )
    fig.savefig(path, dpi=160)


def run(data: Path, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    sp = specs(data)
    scans, regions = load_scans(data)
    boot = bootstrap(scans, sp)
    write_json(out / "bootstrap.json", boot)
    ci_figure(boot, out / "public_test_intervals.png")
    blend = blend_components(scans, sp)
    cnn = cnn_sensitivity(data, scans, regions, sp)
    imp = feature_importance(data, workers=max(1, min(6, (os.cpu_count() or 2) // 2)))
    write_json(out / "importance.json", dict(v3=imp, chip_blend=blend))
    importance_figure(imp, blend, out / "drivers.png")
    occlusion_figure(cnn, out / "cnn_occlusion.png")
    cnn_out = {k: v for k, v in cnn.items() if not k.startswith("_")}
    write_json(out / "cnn_sensitivity.json", cnn_out)
    summary = dict(bootstrap=boot, importance=dict(v3=imp, chip_blend=blend), cnn=cnn_out)
    write_json(out / "summary.json", summary)
    return summary
