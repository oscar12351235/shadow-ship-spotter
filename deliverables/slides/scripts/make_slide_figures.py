"""Presentation-scale figures for the two decks, from the project's cached artefacts.

    uv run --locked --extra ml python deliverables/slides/scripts/make_slide_figures.py [step ...]

The data are those of the report's figures (deliverables/paper/scripts/make_figures.py), recomposed
for 16:9 slides: larger type in the decks' typeface, one message per figure, and the decks' semantic
palette. Nothing is retrained. Writes deliverables/slides/figures/*.pdf|png.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from PIL import Image  # noqa: E402

from shadow_ship_spotter.ml import explain, public_test  # noqa: E402
from shadow_ship_spotter.ml.grd_review import Pool  # noqa: E402
from shadow_ship_spotter.paths import DATA_DIR  # noqa: E402

HERE = Path(__file__).resolve().parents[1]
OUT = HERE / "figures"
OUT.mkdir(parents=True, exist_ok=True)
PAPER = HERE.parent / "paper" / "figures"
sys.path.insert(0, str(HERE.parent / "paper" / "scripts"))
import make_figures as paperfig  # noqa: E402

V3 = DATA_DIR / "processed/ml-pilot/v3"
API = DATA_DIR / "processed/detections/api"
NORTH_SEA = "6df270eeef761a24"  # Sentinel-1A, 28 Sep 2020, near Esbjerg (the app's reveal example)

# Semantic palette shared with deliverables/slides/sss.sty
NAVY, TEAL, OCEAN, ACCENT, OCHRE = "#0E2A47", "#167F86", "#2F80D8", "#E4572E", "#D9A441"
INK, MUTED, GREY, PALE = "#1D2733", "#5E6873", "#9A968E", "#DDE3EA"
MODEL = {"contrast": GREY, "v3": "#86A9D2", "cnn_alone": TEAL, "chip": NAVY}
NAME = {
    "contrast": "Contrast rule (benchmark)",
    "v3": "GBDT, 14 features",
    "cnn_alone": "CNN, image patches",
    "chip": "CNN + GBDT blend",
}
STATUS = {
    "matched": OCEAN,
    "unmatched": ACCENT,
    "fixed_structure": OCHRE,
    "insufficient": "#B9B5AD",
}
paperfig.STATUS.update(STATUS)

# Source Sans Pro (SIL OFL), as in the decks: from slides/fonts or tectonic's bundle cache
_FONTS = sorted((HERE / "fonts").glob("SourceSansPro-*.otf")) or sorted(
    (Path.home() / "Library/Caches/Tectonic").glob("**/SourceSansPro-*.otf")
)
for f in _FONTS:
    font_manager.fontManager.addfont(str(f))
plt.rcParams.update(
    {
        "font.family": "Source Sans Pro" if _FONTS else "DejaVu Sans",
        "mathtext.fontset": "custom",
        "mathtext.rm": "Source Sans Pro",
        "mathtext.it": "Source Sans Pro:italic",
        "font.size": 13,
        "axes.titlesize": 13,
        "axes.labelsize": 13,
        "xtick.labelsize": 12,
        "ytick.labelsize": 12,
        "legend.fontsize": 12,
        "axes.linewidth": 0.8,
        "axes.edgecolor": MUTED,
        "axes.labelcolor": INK,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "xtick.labelcolor": INK,
        "ytick.labelcolor": INK,
        "text.color": INK,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "pdf.fonttype": 42,
        "savefig.dpi": 300,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.03,
    }
)


def save(fig, name, **kw):
    fig.savefig(OUT / name, facecolor=kw.pop("facecolor", "white"), **kw)
    plt.close(fig)


def bare(ax):
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)


# --------------------------------------------------------------------- maps


def maps():
    cov = json.load(open(PAPER / "scs_coverage.json"))
    polys = paperfig.land("50m")
    lons, lats = np.array(cov["lons"]), np.array(cov["lats"])
    counts = np.ma.masked_equal(np.array(cov["counts"], float), 0)
    cmap = LinearSegmentedColormap.from_list("days", ["#D8E6F3", "#2F80D8", NAVY])
    fig, ax = plt.subplots(figsize=(5.6, 6.0))
    m = ax.pcolormesh(
        np.r_[lons, lons[-1] + 0.5], np.r_[lats, lats[-1] + 0.5], counts, cmap=cmap, vmin=1, vmax=30
    )
    paperfig.draw_land(ax, polys, (105, 122, 0, 25.5))
    for name, (x, y), off in (
        ("Pingtan", (119.73, 25.49), (-52, -14)),
        ("Hainan", (110.45, 18.4), (6, 3)),
        ("Paracel Is.", (112.0, 16.5), (6, 3)),
        ("Spratly Is.", (114.4, 10.0), (6, 3)),
    ):
        ax.plot(x, y, marker="s", ms=6, mfc="none", mec=ACCENT, mew=1.4)
        ax.annotate(name, (x, y), xytext=off, textcoords="offset points", fontsize=12, color=INK)
    ax.set_xticks([106, 110, 114, 118, 122])
    paperfig.deg(ax)
    cb = fig.colorbar(m, ax=ax, fraction=0.04, pad=0.02)
    cb.set_label("Sentinel-1 acquisition days, Sep–Oct 2026")
    cb.outline.set_visible(False)
    save(fig, "s_scs_revisit.pdf")

    import pandas as pd

    pins = paperfig.grd_review.load_pins(DATA_DIR)
    roles = paperfig.grd_review.acquisitions(pins)
    centres = {}
    for alias in pins["windows"]:
        c = pd.read_parquet(V3 / "grd-scans" / alias / "candidates.parquet", columns=["lon", "lat"])
        centres[alias] = (c.lon.median(), c.lat.median())
    pub = []
    for d in sorted((V3 / "grd-public-scans").iterdir()):
        c = pd.read_parquet(d / "candidates.parquet", columns=["lon", "lat"])
        pub.append((c.lon.median(), c.lat.median()))
    fig, ax = plt.subplots(figsize=(4.6, 5.9))
    paperfig.draw_land(ax, polys, (-30, 30, -6, 70))
    x, y = zip(*pub, strict=True)
    ax.scatter(
        x,
        y,
        s=30,
        facecolors="none",
        edgecolors=GREY,
        lw=1.1,
        label=f"Final test ({len(pub)})",
        zorder=3,
    )
    for role, col, mk, lab in (
        ("train", NAVY, "o", "Training"),
        ("validation", TEAL, "s", "Validation"),
        ("test", "#86A9D2", "^", "Development test"),
    ):
        pts = [centres[a] for a in roles[role] + (roles["evaluated"] if role == "test" else [])]
        x, y = zip(*pts, strict=True)
        ax.scatter(x, y, s=38, c=col, marker=mk, lw=0, label=f"{lab} ({len(pts)})", zorder=4)
    ax.legend(loc="lower left", frameon=False, handletextpad=0.3, fontsize=11.5)
    paperfig.deg(ax)
    save(fig, "s_training_sites.pdf")


# --------------------------------------------------------------------- results


def _curves():
    sp = explain.specs(DATA_DIR)
    scans, _ = explain.load_scans(DATA_DIR)
    pool = Pool(scans)
    vessels = sum(p["reviewed_vessels"] for p in pool.parts)
    area = sum(p["area_km2"] for p in pool.parts)
    out = {}
    for m in explain.MODELS:
        _, found, cand = explain._grid(pool, sp[m]["recall_field"], n=160)
        f, c = found.sum(0), cand.sum(0)
        out[m] = (100 * (c - f) / area, 100 * f / vessels)
    return out, area


def results():
    curves, area = _curves()
    conf = json.load(open(PAPER / "experiments.json"))["confusion_public_test"]

    fig, ax = plt.subplots(figsize=(7.4, 4.9))
    for m in explain.MODELS:
        alr, rec = curves[m]
        ok = alr > 0.3
        ax.plot(alr[ok], rec[ok], color=MODEL[m], lw=2.6 if m == "chip" else 2.0, label=NAME[m])
        k = conf[m]["budget"]
        ax.plot(
            100 * (k["alerts"] - k["tp"]) / area,
            100 * k["recall"],
            "s",
            ms=8,
            color=MODEL[m],
            mec="white",
            mew=1.2,
        )
    ax.set_xscale("log")
    ax.axvline(5, color=MUTED, lw=1, ls="--")
    ax.text(5.5, 3, "budget: 5 alerts / 100 km²", color=MUTED, fontsize=11.5)
    ax.axhline(90, color=MUTED, lw=1, ls=":")
    ax.text(310, 86.5, "90% target", color=MUTED, fontsize=11.5)
    ax.set_xlabel("Additional alerts per 100 km² of searched sea (log scale)")
    ax.set_ylabel("Reviewed vessels recovered (%)")
    ax.set_xlim(0.9, 1300)
    ax.set_ylim(0, 100)
    ax.legend(loc="lower right", frameon=False, bbox_to_anchor=(1.0, 0.08))
    save(fig, "s_tradeoff.pdf")

    # Sales version: the benchmark and the product only, annotated at the two reading points
    fig, ax = plt.subplots(figsize=(7.2, 4.7))
    for m, lab in (("contrast", "Brightness-contrast rule"), ("chip", "Shadow Ship Spotter")):
        alr, rec = curves[m]
        ok = alr > 0.3
        ax.plot(alr[ok], rec[ok], color=MODEL[m], lw=3.0, label=lab)
    ax.set_xscale("log")
    for x, col in ((23.8, NAVY), (159.7, GREY)):
        ax.plot([x, x], [0, 85], color=col, lw=1.1, ls="--")
        ax.plot(x, 85, "o", color=col, ms=8, mec="white", mew=1.4)
    ax.annotate(
        "", xy=(25.5, 85), xytext=(150, 85), arrowprops=dict(arrowstyle="<->", color=INK, lw=1.2)
    )
    ax.text(
        62,
        77,
        "6.7× fewer alerts\nfor 85% of vessels",
        ha="center",
        va="top",
        fontsize=12.5,
        color=INK,
    )
    for y, col in ((61.1, NAVY), (25.4, GREY)):
        ax.plot(5, y, "o", color=col, ms=8, mec="white", mew=1.4)
        ax.text(
            5.7,
            y - 6,
            f"{y:.0f}%",
            ha="left",
            va="center",
            fontsize=13.5,
            color=col,
            fontweight="semibold",
        )
    ax.axvline(5, color=MUTED, lw=1, ls=":")
    ax.text(5.6, 4, "review budget", color=MUTED, fontsize=11.5)
    ax.set_xlabel("Alerts to review per 100 km² (log scale)")
    ax.set_ylabel("Vessels found (%)")
    ax.set_xlim(1.5, 1300)
    ax.set_ylim(0, 100)
    ax.set_xticks(
        [2, 5, 10, 20, 50, 100, 200, 500, 1000],
        ["2", "5", "10", "20", "50", "100", "200", "500", "1000"],
    )
    ax.minorticks_off()
    ax.legend(loc="lower right", frameon=False)
    save(fig, "s_tradeoff_sales.pdf")

    boot = json.load(open(V3 / "public-explain/bootstrap.json"))
    fig, ax = plt.subplots(figsize=(6.4, 3.3))
    for i, m in enumerate(explain.MODELS[::-1]):
        v = boot["metrics"][m]["recall_at_5_alerts"]
        lo, hi = 100 * v["ci95"][0], 100 * v["ci95"][1]
        ax.plot([lo, hi], [i, i], color=MODEL[m], lw=8, solid_capstyle="butt", alpha=0.3)
        ax.plot(100 * v["estimate"], i, "o", color=MODEL[m], ms=11, mec="white", mew=1.5)
        ax.text(
            hi + 1.5,
            i,
            f"{100 * v['estimate']:.1f}%  ({lo:.1f}–{hi:.1f})",
            va="center",
            fontsize=12,
            color=INK,
        )
    ax.set_yticks(range(4), [NAME[m] for m in explain.MODELS[::-1]])
    ax.set_xlim(18, 90)
    ax.set_xticks([20, 30, 40, 50, 60, 70])
    ax.set_xlabel("Recall at 5 additional alerts per 100 km²")
    bare(ax)
    save(fig, "s_bootstrap.pdf")

    fig, ax = plt.subplots(figsize=(7.0, 3.3))
    y = np.arange(4)[::-1]
    for yi, m in zip(y, explain.MODELS, strict=True):
        k = conf[m]["budget"]
        left = 0
        for val, col, lab in (
            (k["tp"], NAVY, "reviewed vessel"),
            (k["fp_reviewed_non_vessel"], GREY, "reviewed non-vessel"),
            (k["fp_unreviewed"], PALE, "no reviewed object"),
        ):
            ax.barh(
                yi, val, left=left, color=col, height=0.6, label=lab if m == "contrast" else None
            )
            left += val
        ax.text(
            left + 300,
            yi,
            f"recall {100 * k['recall']:.1f}%, precision ≥ {100 * k['precision_lower_bound']:.1f}%",
            va="center",
            fontsize=11.5,
        )
    ax.set_yticks(y, [NAME[m] for m in explain.MODELS])
    ax.set_xlabel("Alerts in the frozen budget queue, 131 test acquisitions")
    ax.set_xlim(0, 44000)
    ax.legend(loc="upper center", bbox_to_anchor=(0.45, -0.3), ncol=3, frameon=False)
    bare(ax)
    save(fig, "s_alert_composition.pdf")

    reg = json.load(open(PAPER / "experiments.json"))["regional_bootstrap"]
    fig, ax = plt.subplots(figsize=(6.6, 3.2))
    order = ["West Africa", "Mediterranean and Adriatic", "North Sea, Norway and Iceland"]
    for i, r in enumerate(order[::-1]):
        for dy, m in ((-0.17, "v3"), (0.17, "chip")):
            v = reg[r][m]
            lo, hi = 100 * v["ci95"][0], 100 * v["ci95"][1]
            ax.plot(
                [lo, hi], [i + dy, i + dy], color=MODEL[m], lw=7, alpha=0.3, solid_capstyle="butt"
            )
            ax.plot(
                100 * v["estimate"],
                i + dy,
                "o",
                color=MODEL[m],
                ms=9,
                mec="white",
                mew=1.3,
                label=NAME[m] if i == 0 else None,
            )
            ax.text(hi + 1.2, i + dy, f"{100 * v['estimate']:.1f}%", va="center", fontsize=11.5)
    ax.set_yticks(
        range(3),
        [f"{r}\n{reg[r]['acquisitions']} acq., {reg[r]['vessels']:,} vessels" for r in order[::-1]],
        fontsize=11.5,
    )
    ax.set_xlim(25, 95)
    ax.set_xlabel("Recall at 5 additional alerts per 100 km² (95% interval)")
    ax.legend(loc="lower right", frameon=False, fontsize=11)
    bare(ax)
    save(fig, "s_regional.pdf")


def drivers():
    imp = json.load(open(V3 / "public-explain/importance.json"))
    cnn = json.load(open(V3 / "public-explain/cnn_sensitivity.json"))
    rows = list(imp["v3"]["groups"].items())[::-1]
    fig, ax = plt.subplots(figsize=(6.0, 3.7))
    yy = np.arange(len(rows))
    vals = [100 * r["recall_at_5_alerts_drop"] for _, r in rows]
    ax.barh(yy, vals, color=[NAVY if v > 15 else "#86A9D2" for v in vals], height=0.6)
    for yi, v in zip(yy, vals, strict=True):
        ax.text(max(v, 0) + 0.7, yi, f"{v:.1f}", va="center", fontsize=12)
    ax.set_yticks(yy, [g for g, _ in rows], fontsize=12)
    ax.set_xlabel("Recall points lost when the group is permuted")
    bare(ax)
    save(fig, "s_importance.pdf")
    mv, ma = np.array(cnn["occlusion"]["mean_map_vessels"]), np.array(
        cnn["occlusion"]["mean_map_alerts"]
    )
    lim = float(max(np.abs(mv).max(), np.abs(ma).max()))
    cmap = LinearSegmentedColormap.from_list("occ", ["#2F80D8", "#F7F7F5", ACCENT])
    fig, axes = plt.subplots(1, 2, figsize=(5.6, 3.0))
    for ax, m, t in ((axes[0], mv, "Vessels (644 patches)"), (axes[1], ma, "False alerts (1,464)")):
        im = ax.imshow(m, cmap=cmap, vmin=-lim, vmax=lim, extent=(-160, 160, 160, -160))
        ax.set_title(t, loc="left", fontsize=12)
        ax.set_xticks([-150, 0, 150])
        ax.set_yticks([-150, 0, 150])
        ax.set_xlabel("m from peak")
    cb = fig.colorbar(im, ax=axes, fraction=0.03, pad=0.03)
    cb.set_label("Drop in CNN logit")
    cb.outline.set_visible(False)
    save(fig, "s_occlusion.pdf")


def matching():
    exp = json.load(open(PAPER / "experiments.json"))
    g = exp["ais_gate_sensitivity_north_sea"]["budget"]
    gates = np.array(g["gates"])
    fig, ax = plt.subplots(figsize=(5.4, 3.9))
    ax.fill_between(
        gates,
        0,
        g["null_p95"],
        color=GREY,
        alpha=0.22,
        lw=0,
        label="chance: AIS shifted 2–5 km (95th pct)",
    )
    ax.plot(gates, g["null_mean"], color=GREY, lw=1.4)
    ax.plot(
        gates,
        g["corrected"],
        color=OCEAN,
        lw=2.6,
        marker="o",
        ms=5,
        label="detections matched to AIS",
    )
    ax.axvline(300, color=MUTED, lw=1, ls="--")
    ax.text(300 * 1.07, 24, "300 m gate", color=MUTED, fontsize=12)
    ax.set_xscale("log")
    ax.set_xlabel("Matching gate (m, log scale)")
    ax.set_ylabel("One-to-one matches, budget queue")
    ax.legend(frameon=False, loc="upper left", fontsize=11.5)
    save(fig, "s_gate.pdf")

    fig, ax = plt.subplots(figsize=(4.2, 3.9))
    vals = [(156, 278), (0, 198)]
    ax.bar([0, 1], [100 * m / n for m, n in vals], color=[OCEAN, OCEAN], width=0.55)
    for x, (m, n) in enumerate(vals):
        ax.text(x, 100 * m / n + 2.5, f"{100 * m / n:.0f}%  ({m}/{n})", ha="center", fontsize=13)
    ax.set_xticks([0, 1], ["13 passes\n10:01–10:09 UTC", "10 passes\n21:51 UTC"])
    ax.set_ylim(0, 70)
    ax.set_ylabel("GFW detections matched to AIS (%)")
    save(fig, "s_pass_time.pdf")

    per = exp["persistence_pingtan"]
    fig, ax = plt.subplots(figsize=(5.2, 3.9))
    ax.plot(
        per["radius"],
        per["persistent_budget"],
        color=OCHRE,
        lw=2.6,
        marker="o",
        ms=5,
        label="all budget detections",
    )
    ax.plot(
        per["radius"],
        per["persistent_gfw"],
        color=OCEAN,
        lw=2.0,
        marker="o",
        ms=4,
        label="on a vessel GFW detected",
    )
    ax.plot(
        per["radius"],
        per["chance"],
        color=GREY,
        lw=2.0,
        marker="o",
        ms=4,
        label="chance (1 km shift)",
    )
    ax.axvline(30, color=MUTED, lw=1, ls="--")
    ax.set_xlabel("Persistence radius ρ (m)")
    ax.set_ylabel("Seen again on another pass (%)")
    ax.legend(frameon=False, loc="center right", fontsize=11.5)
    save(fig, "s_persistence.pdf")


def features():
    import pandas as pd

    t = pd.read_csv(V3 / "candidate-grd/priority_training_examples.csv")
    fig, ax = plt.subplots(figsize=(5.4, 3.5))
    v = np.log10(np.clip(t.vh_patch.to_numpy(float), 1e-2, None))
    bins = np.linspace(-0.4, 2.6, 60)
    for o, lab, col in (
        ("unreviewed_background", "background (174,000)", GREY),
        ("reviewed_non_vessel", "reviewed non-vessel (885)", ACCENT),
        ("matched_vessel", "reviewed vessel (2,281)", NAVY),
    ):
        ax.hist(
            v[(t.outcome == o).to_numpy()],
            bins=bins,
            density=True,
            histtype="step",
            lw=2.0,
            color=col,
            label=lab,
        )
    ax.set_xlabel("VH contrast with the surrounding sea, log$_{10}\\,\\bar\\kappa_{VH}$")
    ax.set_yticks([])
    ax.spines["left"].set_visible(False)
    ax.legend(frameon=False, loc="upper right", fontsize=11.5)
    save(fig, "s_feature_vh.pdf")


# --------------------------------------------------------------------- imagery


def _dark_legend(ax, loc):
    leg = ax.legend(
        loc=loc,
        frameon=True,
        facecolor="#101418",
        edgecolor="none",
        labelcolor="white",
        fontsize=11.5,
        markerscale=1.2,
    )
    leg.get_frame().set_alpha(0.85)


def imagery():
    for key, crop, name, ais, lat, size in (
        (NORTH_SEA, None, "s_northsea.png", True, 55.45, (6.6, 6.6)),
        (
            "3dc34ca2b9eda73f",
            (119.5, 119.86, 25.40, 25.70),
            "s_pingtan.png",
            False,
            25.55,
            (6.6, 6.0),
        ),
    ):
        fig, ax = plt.subplots(figsize=size)
        _, ext = paperfig.radar_panel(ax, key, crop=crop, ais=ais, queue="budget")
        for c in ax.collections:
            c.set_sizes([60 if c.get_label() != "AIS at imaging time" else 40])
            c.set_linewidth(1.7 if c.get_label() != "AIS at imaging time" else 1.1)
        paperfig.scale_bar(ax, ext, 5, lat)
        ax.tick_params(labelsize=10.5)
        _dark_legend(ax, "upper right" if ais else "lower right")
        fig.savefig(OUT / name, dpi=250)
        plt.close(fig)

    # Full-bleed North Sea scene for the title slides (no axes, budget queue by AIS status)
    fig = plt.figure(figsize=(7.0, 7.0))
    ax = fig.add_axes([0, 0, 1, 1])
    paperfig.radar_panel(ax, NORTH_SEA, crop=(8.0, 8.45, 55.33, 55.585), ais=False, queue="budget")
    for c in ax.collections:
        c.set_sizes([70])
        c.set_linewidth(1.8)
    ax.set_axis_off()
    fig.savefig(
        OUT / "hero_northsea.png", dpi=220, facecolor="#111111", bbox_inches=None, pad_inches=0
    )
    plt.close(fig)

    # Pipeline panels: one crop, three stages
    crop = (8.15, 8.40, 55.38, 55.52)
    g = json.load(open(API / f"{NORTH_SEA}.geojson"))
    det = [f for f in g["features"] if f["properties"]["kind"] == "detection"]
    for stage in ("radar", "queue", "status"):
        fig = plt.figure(figsize=(3.0, 3.0))
        ax = fig.add_axes([0, 0, 1, 1])
        paperfig.radar_panel(ax, NORTH_SEA, crop=crop, statuses=(), ais=False)
        if stage == "queue":
            pts = np.array([f["geometry"]["coordinates"] for f in det])
            ax.scatter(
                pts[:, 0],
                pts[:, 1],
                s=55,
                facecolors="none",
                edgecolors="#F2D16B",
                lw=1.4,
                zorder=5,
            )
        if stage == "status":
            for st, col in STATUS.items():
                pts = [
                    f["geometry"]["coordinates"]
                    for f in det
                    if f["properties"]["queue"] == "budget" and f["properties"]["status"] == st
                ]
                if pts:
                    p = np.array(pts)
                    ax.scatter(
                        p[:, 0], p[:, 1], s=60, facecolors="none", edgecolors=col, lw=1.7, zorder=5
                    )
            av = np.array(
                [
                    f["geometry"]["coordinates"]
                    for f in g["features"]
                    if f["properties"]["kind"] == "ais_vessel"
                ]
            )
            ax.scatter(av[:, 0], av[:, 1], s=40, c="white", marker="+", lw=1.1, zorder=6)
        ax.set_xlim(crop[0], crop[1])
        ax.set_ylim(crop[2], crop[3])
        ax.set_axis_off()
        fig.savefig(
            OUT / f"pipe_{stage}.png", dpi=200, facecolor="#111111", bbox_inches=None, pad_inches=0
        )
        plt.close(fig)


def chips():
    """The five CNN input channels of one test-set vessel patch (for the architecture diagram)."""
    from shadow_ship_spotter.ml.candidates import water_domain
    from shadow_ship_spotter.ml.cfar import assign
    from shadow_ship_spotter.ml.chip_ranker import chips as cut_chips

    sp = explain.specs(DATA_DIR)
    scans, regions = explain.load_scans(DATA_DIR)
    pins = public_test.load_pins(DATA_DIR)
    chip = sp["chip"]
    idx = [i for i, r in enumerate(regions) if r == "Mediterranean and Adriatic"]
    s = scans[idx[len(idx) // 3]]
    c = s.candidates
    top = c[c[chip["budget_field"]] >= chip["budget_cut"]].sort_values(
        chip["budget_field"], ascending=False
    )
    lab = s.labels[s.labels.scored & s.labels.target.eq("vessel")]
    m = assign(lab[["row", "col"]].to_numpy(float), top[["row", "col"]].to_numpy(float), 20.0)
    hit = np.zeros(len(top), bool)
    hit[[j for _, j, _ in m]] = True
    win = public_test._window(DATA_DIR, pins, s.scene.alias, False)
    vv, vh = win.sigma0()
    cover, fallback = win.water()
    water = water_domain(cover, fallback)[1]
    r0, c0 = int(top.row.to_numpy()[hit][0]), int(top.col.to_numpy()[hit][0])
    x = cut_chips(np.stack([vv, vh]), water, [r0], [c0])[0].astype(float)
    for k, n in enumerate(["vv", "vh", "vv_rel", "vh_rel", "water"]):
        a = x[k]
        lo, hi = (np.nanmin(a), np.nanmax(a)) if k < 4 else (0, 1)
        img = np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1)
        rgb = (plt.get_cmap("gray")(img)[..., :3] * 255).astype(np.uint8)
        Image.fromarray(rgb).resize((160, 160), Image.NEAREST).save(OUT / f"chan_{n}.png")


if __name__ == "__main__":
    steps = [maps, results, drivers, matching, features, imagery, chips]
    only = set(sys.argv[1:])
    for f in steps:
        if not only or f.__name__ in only:
            print("…", f.__name__, flush=True)
            f()
