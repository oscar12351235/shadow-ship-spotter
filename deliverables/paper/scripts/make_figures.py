"""Figures and supplementary experiments for the paper, from the project's cached artefacts.

    uv run --locked --extra ml python deliverables/paper/scripts/make_figures.py

Nothing is retrained: every number comes from the frozen models, the cached public-test scans,
the North Sea reveal and the application results. Outputs: deliverables/paper/figures/*.pdf|png
and deliverables/paper/figures/experiments.json (quoted in the text).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from scipy.optimize import linear_sum_assignment  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402
from shapely.geometry import box as sbox  # noqa: E402
from shapely.geometry import shape  # noqa: E402

from shadow_ship_spotter.ml import explain, grd_review, public_test  # noqa: E402
from shadow_ship_spotter.ml.grd_review import Pool  # noqa: E402
from shadow_ship_spotter.paths import DATA_DIR  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "figures"
OUT.mkdir(parents=True, exist_ok=True)
V3 = DATA_DIR / "processed/ml-pilot/v3"
API = DATA_DIR / "processed/detections/api"
plt.rcParams.update(
    {
        "font.family": "DejaVu Sans",
        "font.size": 7,
        "axes.titlesize": 7.5,
        "axes.labelsize": 7,
        "xtick.labelsize": 6.5,
        "ytick.labelsize": 6.5,
        "legend.fontsize": 6.3,
        "axes.linewidth": 0.6,
        "xtick.major.width": 0.6,
        "ytick.major.width": 0.6,
        "pdf.fonttype": 42,
        "savefig.dpi": 300,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)
COL = {"contrast": "#8d8c86", "v3": "#2a78d6", "cnn_alone": "#eb6834", "chip": "#1baf7a"}
NAME = {
    "contrast": "Contrast rule (benchmark)",
    "v3": "GBDT, 14 features",
    "cnn_alone": "CNN, patches only",
    "chip": "CNN + GBDT blend (final)",
}
STATUS = {
    "matched": "#2a78d6",
    "unmatched": "#eb6834",
    "fixed_structure": "#1baf7a",
    "insufficient": "#8d8c86",
}
RESULTS: dict = {}


def letter(ax, s, x=-0.14, y=1.04):
    ax.text(x, y, s, transform=ax.transAxes, fontweight="bold", fontsize=9, va="bottom", ha="left")


def land(res="50m"):
    feats = json.load(open(DATA_DIR / f"raw/naturalearth/ne_{res}_land.geojson"))["features"]
    return [shape(f["geometry"]) for f in feats]


def draw_land(ax, polys, extent):
    view = sbox(extent[0], extent[2], extent[1], extent[3])
    for g in polys:
        if not g.intersects(view):
            continue
        g = g.intersection(view.buffer(1))
        for p in getattr(g, "geoms", [g]):
            if p.geom_type != "Polygon":
                continue
            x, y = p.exterior.xy
            ax.fill(x, y, color="#e9e7e0", ec="#8f8d86", lw=0.3, zorder=1)
    ax.set_xlim(extent[0], extent[1])
    ax.set_ylim(extent[2], extent[3])
    ax.set_aspect(1 / np.cos(np.radians((extent[2] + extent[3]) / 2)))


def deg(ax):
    ax.xaxis.set_major_formatter(lambda v, _: f"{abs(v):.0f}°{'E' if v >= 0 else 'W'}")
    ax.yaxis.set_major_formatter(lambda v, _: f"{abs(v):.0f}°{'N' if v >= 0 else 'S'}")


# ------------------------------------------------------------------ study area


def fig_study_area():
    pins = grd_review.load_pins(DATA_DIR)
    roles = grd_review.acquisitions(pins)
    centres = {}
    for alias in pins["windows"]:
        c = pd.read_parquet(V3 / "grd-scans" / alias / "candidates.parquet", columns=["lon", "lat"])
        centres[alias] = (c.lon.median(), c.lat.median())
    pub = []
    for d in sorted((V3 / "grd-public-scans").iterdir()):
        c = pd.read_parquet(d / "candidates.parquet", columns=["lon", "lat"])
        pub.append((c.lon.median(), c.lat.median()))
    cov = json.load(open(OUT / "scs_coverage.json"))
    polys = land("50m")
    fig = plt.figure(figsize=(7.2, 3.55))
    a = fig.add_axes([0.05, 0.1, 0.36, 0.84])
    b = fig.add_axes([0.47, 0.1, 0.48, 0.84])
    draw_land(a, polys, (-32, 32, -8, 72))
    px, py = zip(*pub, strict=True)
    a.scatter(
        px,
        py,
        s=9,
        facecolors="none",
        edgecolors="#52514e",
        lw=0.6,
        zorder=3,
        label=f"Public test ({len(pub)})",
    )
    style = {
        "train": ("#2a78d6", "o", "Training"),
        "validation": ("#eb6834", "s", "Validation"),
        "test": ("#1baf7a", "^", "Test (untouched)"),
        "evaluated": ("#1baf7a", "v", "Test (reported earlier)"),
    }
    for role, (col, mk, lab) in style.items():
        pts = [centres[x] for x in roles[role]]
        if pts:
            x, y = zip(*pts, strict=True)
            a.scatter(x, y, s=12, c=col, marker=mk, zorder=4, lw=0, label=f"{lab} ({len(pts)})")
    a.legend(loc="lower left", frameon=False, handletextpad=0.2, borderaxespad=0.2)
    deg(a)
    a.set_title("Labelled Sentinel-1 acquisitions (xView3-SAR, 2020)", loc="left")
    letter(a, "a", -0.16)
    lons, lats = np.array(cov["lons"]), np.array(cov["lats"])
    counts = np.ma.masked_equal(np.array(cov["counts"], float), 0)
    cmap = LinearSegmentedColormap.from_list("days", ["#dbe8f7", "#2a78d6", "#0b3a75"])
    m = b.pcolormesh(
        np.r_[lons, lons[-1] + 0.5],
        np.r_[lats, lats[-1] + 0.5],
        counts,
        cmap=cmap,
        vmin=1,
        vmax=30,
        zorder=0,
    )
    draw_land(b, polys, (105, 122, 0, 25.5))
    zones = {
        "Pingtan": (119.73, 25.49),
        "Pearl River": (114.05, 22.15),
        "Hainan": (110.45, 18.4),
        "Vung Tau": (107.2, 10.25),
        "Spratly Is.": (114.4, 10.0),
        "Paracel Is.": (112.0, 16.5),
    }
    for name, (x, y) in zones.items():
        b.plot(x, y, marker="s", ms=3.5, mfc="none", mec="#0b0b0b", mew=0.8, zorder=5)
        off = (-30, -9) if name == "Pingtan" else (4, 3)
        b.annotate(name, (x, y), xytext=off, textcoords="offset points", fontsize=6.2, zorder=6)
    cb = fig.colorbar(m, ax=b, fraction=0.035, pad=0.02)
    cb.set_label("Acquisition days, Sep–Oct 2026")
    cb.outline.set_linewidth(0.4)
    b.set_xticks([106, 110, 114, 118, 122])
    deg(b)
    b.set_title("Sentinel-1 revisit, South China Sea", loc="left")
    letter(b, "b", -0.1)
    fig.savefig(OUT / "fig_study_area.pdf")
    RESULTS["study_area"] = dict(
        training=len(roles["train"]),
        validation=len(roles["validation"]),
        test=len(roles["test"]) + len(roles["evaluated"]),
        public=len(pub),
        scs_cells=int(counts.count()),
        scs_cells_total=int(counts.size),
        scs_cells_8plus=int((counts >= 8).sum()),
    )


# ------------------------------------------------------------------ features


def fig_features():
    t = pd.read_csv(V3 / "candidate-grd/priority_training_examples.csv")
    groups = {
        "matched_vessel": ("Reviewed vessel", "#2a78d6"),
        "reviewed_non_vessel": ("Reviewed non-vessel", "#eb6834"),
        "unreviewed_background": ("Unreviewed background", "#8d8c86"),
    }
    spec = [
        (
            "vh_patch",
            "VH contrast, 3×3 window (log$_{10}$)",
            lambda v: np.log10(np.clip(v, 1e-2, None)),
        ),
        ("vv_db", "VV backscatter at peak (dB)", lambda v: v),
        ("vh_db", "VH backscatter at peak (dB)", lambda v: v),
        ("signal_fraction", "Fraction of bright pixels, 110 m patch", lambda v: v),
    ]
    fig, axes = plt.subplots(1, 4, figsize=(7.2, 1.9), constrained_layout=True)
    for ax, (f, lab, tr), let in zip(axes, spec, "abcd", strict=True):
        vals = tr(t[f].to_numpy(float))
        lo, hi = np.nanpercentile(vals, [0.5, 99.5])
        bins = np.linspace(lo, hi, 45)
        for o, (name, col) in groups.items():
            v = vals[(t.outcome == o).to_numpy()]
            ax.hist(v, bins=bins, density=True, histtype="step", lw=1.0, color=col, label=name)
        ax.set_xlabel(lab)
        ax.set_yticks([])
        letter(ax, let, -0.08)
    axes[0].set_ylabel("Density")
    axes[0].legend(loc="upper right", frameon=False)
    fig.savefig(OUT / "fig_features.pdf")
    RESULTS["training_rows"] = t.outcome.value_counts().to_dict()


# ------------------------------------------------------------------ training


def fig_training():
    log = json.load(open(V3 / "chip-ranker/training_log.json"))
    ep = [r["epoch"] for r in log]
    fig, axes = plt.subplots(1, 3, figsize=(7.2, 1.85), constrained_layout=True)
    axes[0].plot(ep, [r["train_loss"] for r in log], color="#0b0b0b", lw=1.1, marker="o", ms=2.5)
    axes[0].set_ylabel("Weighted cross-entropy")
    axes[0].set_title("Training loss", loc="left")
    shades = {
        "chip_blend_000": 0.0,
        "chip_blend_025": 0.25,
        "chip_blend_050": 0.5,
        "chip_blend_075": 0.75,
    }
    cm = plt.get_cmap("viridis")
    for f, a in shades.items():
        col = cm(0.15 + a)
        lw = 1.6 if a == 0.25 else 0.9
        axes[1].plot(
            ep,
            [r["validation"][f]["recall_queue_additional_per_100km2"] for r in log],
            color=col,
            lw=lw,
            label=f"α = {a}",
        )
        axes[2].plot(
            ep, [100 * r["validation"][f]["budget_queue_recall"] for r in log], color=col, lw=lw
        )
    axes[1].set_ylabel("Extra alerts / 100 km² at 90% recall")
    axes[1].set_title("Validation workload (8 acquisitions)", loc="left")
    axes[2].set_ylabel("Recall within budget (%)")
    axes[2].set_title("Validation budget queue", loc="left")
    for ax in axes[1:]:
        ax.axvline(11, color="#52514e", lw=0.6, ls="--")
    axes[1].text(
        11.2, axes[1].get_ylim()[0] + 1, "selected", fontsize=6, va="bottom", color="#52514e"
    )
    axes[1].legend(
        frameon=True,
        facecolor="white",
        framealpha=0.92,
        edgecolor="none",
        loc="upper right",
        title="weight on GBDT",
        title_fontsize=6,
        ncol=2,
    )
    for ax, let in zip(axes, "abc", strict=True):
        ax.set_xlabel("Epoch")
        letter(ax, let, -0.3)
    fig.savefig(OUT / "fig_training.pdf")


# ------------------------------------------------------------------ evaluation


def fig_evaluation():
    sp = explain.specs(DATA_DIR)
    scans, regions = explain.load_scans(DATA_DIR)
    pool = Pool(scans)
    vessels = np.array([p["reviewed_vessels"] for p in pool.parts], float)
    area = np.array([p["area_km2"] for p in pool.parts], float)
    curves, conf = {}, {}
    for m in explain.MODELS:
        _, found, cand = explain._grid(pool, sp[m]["recall_field"], n=160)
        f, c = found.sum(0), cand.sum(0)
        curves[m] = dict(
            recall=f / vessels.sum(),
            alerts=100 * (c - f) / area.sum(),
            precision=np.where(c > 0, f / np.maximum(c, 1), np.nan),
        )
        for q in ("recall", "budget"):
            parts = pool.per_scan(sp[m][f"{q}_cut"], sp[m][f"{q}_field"])
            tp = sum(p["found"] for p in parts)
            cnd = sum(p["candidates"] for p in parts)
            kf = sum(p["known_false"] for p in parts)
            prec = tp / cnd
            rec = tp / vessels.sum()
            conf.setdefault(m, {})[q] = dict(
                tp=tp,
                fn=int(vessels.sum() - tp),
                fp_reviewed_non_vessel=kf,
                fp_unreviewed=cnd - tp - kf,
                alerts=cnd,
                precision_lower_bound=round(prec, 4),
                recall=round(rec, 4),
                f1_lower_bound=round(2 * prec * rec / (prec + rec), 4),
            )
    RESULTS["confusion_public_test"] = conf
    RESULTS["public_test_totals"] = dict(
        vessels=int(vessels.sum()),
        area_km2=round(float(area.sum())),
        candidates=int(sum(len(s.candidates) for s in scans)),
    )
    # Regional bootstrap of recall at 5 alerts (chip and v3), 1,000 resamples.
    explain.GRID = 200
    reg = {}
    for r in sorted(set(regions)):
        sub = [s for s, g in zip(scans, regions, strict=True) if g == r]
        b = explain.bootstrap(sub, sp, replicates=1000)
        reg[r] = {m: b["metrics"][m]["recall_at_5_alerts"] for m in ("chip", "v3", "contrast")}
        reg[r]["acquisitions"] = len(sub)
        reg[r]["vessels"] = b["reviewed_vessels"]
    RESULTS["regional_bootstrap"] = reg
    boot = json.load(open(V3 / "public-explain/bootstrap.json"))
    fig, axes = plt.subplots(
        1,
        3,
        figsize=(7.2, 2.25),
        constrained_layout=True,
        gridspec_kw=dict(width_ratios=[1.1, 1, 1.1]),
    )
    a, b, c = axes
    for m in explain.MODELS:
        cv = curves[m]
        ok = cv["alerts"] > 0.3
        a.plot(cv["alerts"][ok], 100 * cv["recall"][ok], color=COL[m], lw=1.2, label=NAME[m])
        b.plot(100 * cv["recall"], 100 * cv["precision"], color=COL[m], lw=1.2)
        for q, mk in (("recall", "o"), ("budget", "s")):
            k = conf[m][q]
            a.plot(
                100 * (k["alerts"] - k["tp"]) / area.sum(),
                100 * k["recall"],
                marker=mk,
                ms=3.5,
                color=COL[m],
                mec="white",
                mew=0.5,
            )
            b.plot(
                100 * k["recall"],
                100 * k["precision_lower_bound"],
                marker=mk,
                ms=3.5,
                color=COL[m],
                mec="white",
                mew=0.5,
            )
    a.set_xscale("log")
    a.set_xlabel("Additional alerts per 100 km² of searched sea")
    a.set_ylabel("Recall of reviewed vessels (%)")
    a.axvline(5, color="#52514e", lw=0.6, ls="--")
    a.axhline(90, color="#52514e", lw=0.6, ls=":")
    a.legend(frameon=False, loc="upper left")
    a.set_title("Workload–recall trade-off", loc="left")
    b.set_xlabel("Recall of reviewed vessels (%)")
    b.set_ylabel("Credited precision (%), lower bound")
    b.set_xlim(0, 100)
    b.set_title("Precision–recall", loc="left")
    y = np.arange(len(explain.MODELS))[::-1]
    for i, m in enumerate(explain.MODELS):
        v = boot["metrics"][m]["recall_at_5_alerts"]
        c.plot(
            [100 * v["ci95"][0], 100 * v["ci95"][1]],
            [y[i], y[i]],
            color=COL[m],
            lw=2.4,
            solid_capstyle="round",
        )
        c.plot(100 * v["estimate"], y[i], "o", color=COL[m], mec="white", mew=0.6, ms=4.5)
        c.text(
            100 * v["ci95"][1] + 1.2, y[i], f"{100 * v['estimate']:.1f}", va="center", fontsize=6.3
        )
    c.set_yticks(
        y, [NAME[m].replace(" (benchmark)", "").replace(" (final)", "") for m in explain.MODELS]
    )
    c.set_xlabel("Recall at 5 alerts / 100 km² (%)")
    c.set_xlim(15, 75)
    c.set_title("95% bootstrap intervals", loc="left")
    for ax, let in zip(axes, "abc", strict=True):
        letter(ax, let, -0.2 if ax is not c else -0.55)
    fig.savefig(OUT / "fig_evaluation.pdf")


# ------------------------------------------------------------------ drivers


def fig_drivers():
    imp = json.load(open(V3 / "public-explain/importance.json"))
    cnn = json.load(open(V3 / "public-explain/cnn_sensitivity.json"))
    fig = plt.figure(figsize=(7.2, 2.3))
    a = fig.add_axes([0.255, 0.2, 0.25, 0.68])
    rows = list(imp["v3"]["groups"].items())[::-1]
    y = np.arange(len(rows))
    vals = [100 * r["recall_at_5_alerts_drop"] for _, r in rows]
    a.barh(
        y,
        vals,
        xerr=[100 * r["recall_at_5_alerts_drop_sd"] for _, r in rows],
        color=COL["v3"],
        height=0.6,
        error_kw=dict(lw=0.6),
    )
    for yi, v in zip(y, vals, strict=True):
        a.text(max(v, 0) + 0.8, yi, f"{v:.1f}", va="center", fontsize=6.2)
    a.set_yticks(y, [g for g, _ in rows])
    a.set_xlabel("Recall points lost at 5 alerts / 100 km²")
    a.set_title("GBDT: permutation importance", loc="left")
    letter(a, "a", -1.0, 1.04)
    b = fig.add_axes([0.575, 0.2, 0.1, 0.68])
    comp = list(imp["chip_blend"]["components"].items())
    vb = [100 * r["recall_at_5_alerts_drop"] for _, r in comp]
    b.bar([0, 1], vb, color=[COL["chip"], COL["v3"]], width=0.6)
    b.set_xticks([0, 1], ["CNN", "GBDT"])
    b.set_ylim(0, 62)
    for i, v in enumerate(vb):
        b.text(i, v + 1.2, f"{v:.1f}", ha="center", fontsize=6.2)
    b.set_ylabel("Recall points lost")
    b.set_title("Blend parts", loc="left")
    letter(b, "b", -0.75, 1.04)
    mv, ma = np.array(cnn["occlusion"]["mean_map_vessels"]), np.array(
        cnn["occlusion"]["mean_map_alerts"]
    )
    lim = float(max(np.abs(mv).max(), np.abs(ma).max()))
    for k, (m, title) in enumerate(((mv, "vessels"), (ma, "false alerts"))):
        ax = fig.add_axes([0.715 + k * 0.13, 0.33, 0.11, 0.55])
        im = ax.imshow(m, cmap="RdBu_r", vmin=-lim, vmax=lim, extent=(-160, 160, 160, -160))
        ax.set_title(title.capitalize(), fontsize=6.4, loc="left")
        ax.set_xticks([-150, 0, 150])
        ax.set_yticks([-150, 0, 150] if k == 0 else [])
        ax.tick_params(labelsize=5.6)
        if k == 0:
            letter(ax, "c", -0.62, 1.07)
    cax = fig.add_axes([0.715, 0.14, 0.24, 0.025])
    cb = fig.colorbar(im, cax=cax, orientation="horizontal")
    cb.ax.tick_params(labelsize=5.5)
    cb.outline.set_linewidth(0.4)
    cb.set_label("Occlusion: drop in CNN logit", fontsize=5.8, labelpad=1)
    fig.savefig(OUT / "fig_drivers.pdf")


# ------------------------------------------------------------------ imagery


def scale_bar(ax, extent, km, lat):
    w = extent[1] - extent[0]
    deg_km = km / (111.32 * np.cos(np.radians(lat)))
    x0 = extent[0] + 0.06 * w
    y0 = extent[2] + 0.06 * (extent[3] - extent[2])
    ax.plot([x0, x0 + deg_km], [y0, y0], color="white", lw=2.2, solid_capstyle="butt", zorder=8)
    ax.text(
        x0 + deg_km / 2,
        y0 + 0.02 * (extent[3] - extent[2]),
        f"{km} km",
        color="white",
        ha="center",
        fontsize=6.3,
        zorder=8,
    )


def radar_panel(
    ax,
    key,
    crop=None,
    statuses=("matched", "unmatched", "fixed_structure", "insufficient"),
    queue="budget",
    ais=True,
):
    from PIL import Image

    g = json.load(open(API / f"{key}.geojson"))
    ov = g["metadata"]["radar_overlay"]
    (s, w), (n, e) = ov["bounds"]
    img = np.asarray(Image.open(API / f"{key}.radar.png").convert("LA"))
    ax.set_facecolor("#111111")
    ax.imshow(
        img[..., 0],
        cmap="gray",
        extent=(w, e, s, n),
        vmin=0,
        vmax=255,
        interpolation="nearest",
        zorder=1,
    )
    det = [
        f
        for f in g["features"]
        if f["properties"]["kind"] == "detection"
        and (queue == "all" or f["properties"]["queue"] == queue)
    ]
    for st in statuses:
        pts = [f["geometry"]["coordinates"] for f in det if f["properties"]["status"] == st]
        if pts:
            x, y = zip(*pts, strict=True)
            ax.scatter(
                x,
                y,
                s=14,
                facecolors="none",
                edgecolors=STATUS[st],
                lw=0.9,
                zorder=5,
                label=st.replace("_", " "),
            )
    if ais:
        av = [
            f["geometry"]["coordinates"]
            for f in g["features"]
            if f["properties"]["kind"] == "ais_vessel"
        ]
        if av:
            x, y = zip(*av, strict=True)
            ax.scatter(
                x, y, s=5, c="white", marker="+", lw=0.6, zorder=6, label="AIS at imaging time"
            )
    ext = crop or (w, e, s, n)
    ax.set_xlim(ext[0], ext[1])
    ax.set_ylim(ext[2], ext[3])
    ax.set_aspect(1 / np.cos(np.radians((ext[2] + ext[3]) / 2)))
    ax.tick_params(labelsize=5.8)
    ax.xaxis.set_major_formatter(lambda v, _: f"{v:.2f}°E")
    ax.yaxis.set_major_formatter(lambda v, _: f"{v:.2f}°N")
    return g, ext


def fig_imagery():
    fig = plt.figure(figsize=(7.2, 3.6))
    a = fig.add_axes([0.06, 0.1, 0.42, 0.82])
    g, ext = radar_panel(a, "6df270eeef761a24")
    scale_bar(a, ext, 5, 55.45)
    a.legend(
        loc="upper right",
        frameon=True,
        facecolor="#222222",
        edgecolor="none",
        labelcolor="white",
        fontsize=5.6,
        markerscale=0.8,
    )
    a.set_title(
        "North Sea, 28 Sep 2020 17:18 UTC (S1A), budget queue vs Danish AIS",
        loc="left",
        fontsize=6.8,
    )
    letter(a, "a", -0.13, 1.01)
    b = fig.add_axes([0.55, 0.1, 0.42, 0.82])
    g2, ext2 = radar_panel(b, "3dc34ca2b9eda73f", crop=(119.5, 119.86, 25.40, 25.70), ais=False)
    scale_bar(b, ext2, 5, 25.55)
    b.set_title(
        "Pingtan, 24 Nov 2026 10:08 UTC (S1D), after the persistence test", loc="left", fontsize=6.8
    )
    b.legend(
        loc="lower right",
        frameon=True,
        facecolor="#222222",
        edgecolor="none",
        labelcolor="white",
        fontsize=5.6,
    )
    letter(b, "b", -0.13, 1.01)
    fig.savefig(OUT / "fig_imagery.png", dpi=320)


def fig_chips():
    """Representative patches from two public-test acquisitions: hits, false alerts, misses."""
    from shadow_ship_spotter.ml.candidates import water_domain
    from shadow_ship_spotter.ml.cfar import assign
    from shadow_ship_spotter.ml.chip_ranker import chips

    sp = explain.specs(DATA_DIR)
    scans, regions = explain.load_scans(DATA_DIR)
    pins = public_test.load_pins(DATA_DIR)
    chip = sp["chip"]
    tp, fp, fn = [], [], []
    picked = []
    for reg in ("West Africa", "Mediterranean and Adriatic", "North Sea, Norway and Iceland"):
        idx = [i for i, r in enumerate(regions) if r == reg]
        picked.append(idx[len(idx) // 3])
    for i in picked:
        s = scans[i]
        c = s.candidates
        top = c[c[chip["budget_field"]] >= chip["budget_cut"]].sort_values(
            chip["budget_field"], ascending=False
        )
        hr = c[c[chip["recall_field"]] >= chip["recall_cut"]]
        lab = s.labels[s.labels.scored & s.labels.target.eq("vessel")]
        lxy = lab[["row", "col"]].to_numpy(float)
        m = assign(lxy, top[["row", "col"]].to_numpy(float), 20.0)
        hit = np.zeros(len(top), bool)
        hit[[j for _, j, _ in m]] = True
        mh = assign(lxy, hr[["row", "col"]].to_numpy(float), 20.0)
        found = np.zeros(len(lab), bool)
        found[[k for k, _, _ in mh]] = True
        win = public_test._window(DATA_DIR, pins, s.scene.alias, False)
        vv, vh = win.sigma0()
        cover, fallback = win.water()
        water = water_domain(cover, fallback)[1]
        bands = np.stack([vv, vh])

        def cut(rows, cols, bands=bands, water=water):
            return chips(bands, water, rows, cols)[:, 0].astype(float) * 10 - 15  # back to VV dB

        tp += list(cut(top.row.to_numpy()[hit][:2], top.col.to_numpy()[hit][:2]))
        fp += list(cut(top.row.to_numpy()[~hit][:2], top.col.to_numpy()[~hit][:2]))
        miss = lab[~found]
        fn += list(cut(miss.row.to_numpy().astype(int)[:2], miss.col.to_numpy().astype(int)[:2]))
    fig, axes = plt.subplots(3, 6, figsize=(3.5, 2.05))
    for r, (row, name) in enumerate(
        ((tp, "Detected vessels"), (fp, "False alerts"), (fn, "Missed vessels"))
    ):
        for k in range(6):
            ax = axes[r, k]
            ax.set_xticks([])
            ax.set_yticks([])
            for sp_ in ax.spines.values():
                sp_.set_visible(False)
            if k < len(row):
                ax.imshow(row[k], cmap="gray", vmin=-25, vmax=0, interpolation="nearest")
        axes[r, 0].set_ylabel(name, fontsize=6, rotation=0, ha="right", va="center")
    fig.subplots_adjust(left=0.27, right=0.99, top=0.97, bottom=0.03, wspace=0.05, hspace=0.08)
    fig.savefig(OUT / "fig_chips.png", dpi=320)


# ------------------------------------------------------------------ AIS matching


def fig_matching():
    det = pd.read_parquet(V3 / "reveal-north-sea/detections.parquet")
    ais = pd.read_parquet(V3 / "reveal-north-sea/ais_at_overpass.parquet")
    ais = ais[ais.in_search]
    A = np.c_[ais.row, ais.col, np.ones(len(ais))]
    coef, *_ = np.linalg.lstsq(A, ais[["apparent_x", "apparent_y"]].to_numpy(), rcond=None)
    resid = np.sqrt(((A @ coef - ais[["apparent_x", "apparent_y"]].to_numpy()) ** 2).sum(1))
    dxy = np.c_[det.row, det.col, np.ones(len(det))] @ coef
    rng = np.random.default_rng(4104)
    gates = np.array([25, 50, 100, 150, 200, 300, 400, 500, 750, 1000])

    def matches(d, a, g):
        if not len(d) or not len(a):
            return 0
        dist = np.linalg.norm(d[:, None, :] - a[None, :, :], axis=2)
        cost = np.where(dist <= g, dist, 1e9)
        r, c = linear_sum_assignment(cost)
        return int((dist[r, c] <= g).sum())

    out = {}
    for q, sel in (
        ("high_recall", det.high_recall.to_numpy(bool)),
        ("budget", det.budget.to_numpy(bool)),
    ):
        d = dxy[sel]
        corr = [matches(d, ais[["apparent_x", "apparent_y"]].to_numpy(), g) for g in gates]
        raw = [matches(d, ais[["x", "y"]].to_numpy(), g) for g in gates]
        null = []
        for _ in range(100):
            ang = rng.uniform(0, 2 * np.pi)
            r = rng.uniform(2000, 5000)
            shifted = ais[["apparent_x", "apparent_y"]].to_numpy() + r * np.array(
                [np.cos(ang), np.sin(ang)]
            )
            null.append([matches(d, shifted, g) for g in gates])
        null = np.array(null)
        out[q] = dict(
            gates=gates.tolist(),
            corrected=corr,
            uncorrected=raw,
            null_mean=null.mean(0).round(2).tolist(),
            null_p95=np.percentile(null, 95, axis=0).tolist(),
        )
    RESULTS["ais_gate_sensitivity_north_sea"] = dict(
        ais_vessels_in_search=int(len(ais)),
        affine_fit_rms_m=round(float(np.sqrt((resid**2).mean())), 2),
        **out,
    )
    fig, axes = plt.subplots(1, 3, figsize=(7.2, 2.0), constrained_layout=True)
    a, b, c = axes
    o = out["high_recall"]
    a.plot(
        gates,
        o["corrected"],
        color="#2a78d6",
        marker="o",
        ms=2.8,
        lw=1.1,
        label="motion-corrected AIS",
    )
    a.plot(
        gates,
        o["uncorrected"],
        color="#eb6834",
        marker="o",
        ms=2.8,
        lw=1.1,
        label="uncorrected AIS",
    )
    a.fill_between(
        gates,
        0,
        o["null_p95"],
        color="#8d8c86",
        alpha=0.25,
        lw=0,
        label="chance (shifted AIS, 95th pct)",
    )
    a.plot(gates, o["null_mean"], color="#8d8c86", lw=0.8)
    a.axvline(300, color="#52514e", lw=0.6, ls="--")
    a.set_xscale("log")
    a.set_xlabel("Matching gate (m)")
    a.set_ylabel("One-to-one matches (of 76 AIS vessels)")
    a.set_title("North Sea: gate sensitivity", loc="left")
    a.legend(frameon=False, loc="upper left", fontsize=5.6)
    passes = {"10:01–10:09 UTC\n(13 ascending)": (156, 278), "21:51 UTC\n(10 descending)": (0, 198)}
    xs = np.arange(len(passes))
    b.bar(xs, [100 * m / n for m, n in passes.values()], color=["#2a78d6", "#eb6834"], width=0.55)
    for x, (m, n) in zip(xs, passes.values(), strict=True):
        b.text(x, 100 * m / n + 2, f"{m}/{n}", ha="center", fontsize=6.2)
    b.set_xticks(xs, list(passes))
    b.set_ylim(0, 75)
    b.set_ylabel("GFW detections matched to AIS (%)")
    b.set_title("Pingtan strip, Sep–Nov 2026", loc="left")
    per = persistence_curve()
    c.plot(
        per["radius"],
        per["persistent_budget"],
        color="#1baf7a",
        marker="o",
        ms=2.8,
        lw=1.1,
        label="budget queue",
    )
    c.plot(
        per["radius"],
        per["persistent_gfw"],
        color="#2a78d6",
        marker="o",
        ms=2.8,
        lw=1.1,
        label="on a GFW vessel",
    )
    c.plot(
        per["radius"],
        per["chance"],
        color="#8d8c86",
        marker="o",
        ms=2.8,
        lw=1.1,
        label="chance (1 km shift)",
    )
    c.axvline(30, color="#52514e", lw=0.6, ls="--")
    c.set_xlabel("Persistence radius (m)")
    c.set_ylabel("Seen on another pass (%)")
    c.set_title("Pingtan: persistence test", loc="left")
    c.legend(frameon=False, loc="center right", fontsize=5.6)
    for ax, let in zip(axes, "abc", strict=True):
        letter(ax, let, -0.4, 1.06)
    fig.savefig(OUT / "fig_matching.pdf")


def persistence_curve():
    from shapely.geometry import Point

    def load(k):
        g = json.load(open(API / f"{k}.geojson"))
        return g, [f for f in g["features"] if f["properties"]["kind"] == "detection"]

    g, det = load("162e6dd41fe01578")
    refs = [load(k) for k in ("ed0eaf92a6121386", "5585e2ccf53c5f08")]
    # GFW cells for 24 Nov 2026 were saved by gfw.detections("sar", ...) to the JSON read below.

    lat0 = np.mean([f["geometry"]["coordinates"][1] for f in det])
    k = np.array([111_320 * np.cos(np.radians(lat0)), 110_540])
    xy = np.array([f["geometry"]["coordinates"] for f in det]) * k
    budget = np.array([f["properties"]["queue"] == "budget" for f in det])
    fps = [shape(r[0]["metadata"]["footprint"]) for r in refs]
    inside = np.array(
        [all(fp.contains(Point(f["geometry"]["coordinates"])) for fp in fps) for f in det]
    )
    trees = [cKDTree(np.array([f["geometry"]["coordinates"] for f in r[1]]) * k) for r in refs]
    cells = json.load(open(OUT / "pingtan_gfw_cells_2026-11-24.json"))
    gxy = np.array(cells) * k
    near_gfw = cKDTree(gxy).query(xy)[0] <= 1000 if len(gxy) else np.zeros(len(det), bool)
    radii = [10, 20, 30, 45, 60, 80, 100, 150]
    res = dict(radius=radii, persistent_budget=[], persistent_gfw=[], chance=[])
    sel = budget & inside
    for R in radii:
        hit = np.array([t.query(xy, distance_upper_bound=R)[0] <= R for t in trees]).any(0)
        sh = np.array([t.query(xy + [1000, 0], distance_upper_bound=R)[0] <= R for t in trees]).any(
            0
        )
        res["persistent_budget"].append(round(100 * hit[sel].mean(), 1))
        res["persistent_gfw"].append(
            round(100 * hit[sel & near_gfw].mean(), 1) if (sel & near_gfw).any() else None
        )
        res["chance"].append(round(100 * sh[sel].mean(), 1))
    res["n_budget_checked"] = int(sel.sum())
    res["n_on_gfw_vessel"] = int((sel & near_gfw).sum())
    RESULTS["persistence_pingtan"] = res
    return res


if __name__ == "__main__":
    steps = [
        fig_study_area,
        fig_features,
        fig_training,
        fig_evaluation,
        fig_drivers,
        fig_imagery,
        fig_chips,
        fig_matching,
    ]
    only = {a for a in sys.argv[1:] if not a.endswith(".json")}
    for f in steps:
        if not only or f.__name__ in only:
            print("…", f.__name__, flush=True)
            f()
    path = OUT / "experiments.json"
    old = json.loads(path.read_text()) if path.exists() else {}
    old.update(RESULTS)
    path.write_text(
        json.dumps(old, indent=2, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    )
    print("wrote", path)
