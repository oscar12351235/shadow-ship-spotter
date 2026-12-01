"""Fresh test on the xView3 public partition: frozen rankers, scored once.

The 150 public acquisitions had reviewed labels released after the challenge. None of them was
used for training, selection or any earlier report. We use the 131 that Planetary Computer serves
as the identical ESA product and that share no datatake with an acquisition we had already used.

The public labels exist only as WGS84 positions (no native-grid copy). Each is placed on the GRD
window through the product's control points, corrected for terrain and the EGM96 geoid. That
correction placed 4,268 validation vessels a median 5.5 m from their published positions. A
label-response check confirms the placement before any model is scored.

Every ranker and cutoff is read from its frozen file; nothing is fitted or chosen here.
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.interpolate import LinearNDInterpolator

from ..data.catalog import COLLECTION, STAC, Scene, pc_asset
from ..data.contracts import SourceError, acquisition_group
from ..data.download import file_hash
from ..data.http import get_json
from ..data.storage import write_json
from . import grd, reveal
from .candidates import Scan, scan_grid

PUBLIC = "raw/xview3/public.csv"
PUBLIC_SHA1 = "8ed2431d0af36bfcc1de51bca4b50af59d1ae16f"
MAPPING = "raw/xview3/ESA_xView3_sceneName_mapping.csv"
ROOT = "raw/pc-grd-public-test"
PINS = "splits/candidate-grd-public-inputs.json"
SCAN_CACHE = "processed/ml-pilot/v3/grd-public-scans"
SCAN_VERSION = "grd-public-scan-v1"
REVIEWED = ("manual", "ais/manual")
SIZE = 6144
FROZEN = {
    "contrast": "processed/ml-pilot/v3/candidate-grd/frozen-contrast.json",
    "v3": "processed/ml-pilot/v3/candidate-grd/frozen-v3_many_acquisitions.json",
    "chip": "processed/ml-pilot/v3/chip-ranker/frozen-chip.json",
}


def region(lat: float) -> str:
    if lat < 15:
        return "West Africa"
    if lat < 50:
        return "Mediterranean and Adriatic"
    return "North Sea, Norway and Iceland"


def _public(data: Path) -> pd.DataFrame:
    path = data / PUBLIC
    if file_hash(path, "sha1") != PUBLIC_SHA1:
        raise ValueError("public.csv differs from the published SHA1")
    table = pd.read_csv(path, low_memory=False)
    return table[table.source.isin(REVIEWED)].reset_index(drop=True)


def absent(exc: SourceError) -> bool:
    """Only a catalogue 404/410 means the product is absent; other failures are transient."""
    return str(exc).endswith(("HTTP 404", "HTTP 410"))


def with_retries(call, attempts: int = 4, wait_s: float = 15.0):
    """Retry a window download after transient provider or network failures."""
    import time

    from rasterio.errors import RasterioIOError

    for attempt in range(attempts):
        try:
            return call()
        except (SourceError, RasterioIOError, OSError) as exc:
            if isinstance(exc, SourceError) and absent(exc) or attempt == attempts - 1:
                raise
            time.sleep(wait_s * (attempt + 1))
    raise AssertionError("unreachable")


def _inverse(gcps, geoid, width: int, height: int, step: int = 128) -> LinearNDInterpolator:
    """WGS84 -> native (row, col) for a whole product, from corrected control points."""
    geo = grd.Geolocation(gcps, geoid=geoid)
    rr, cc = np.meshgrid(
        np.r_[0:height:step, height - 1], np.r_[0:width:step, width - 1], indexing="ij"
    )
    lon, lat = geo(rr.ravel(), cc.ravel())
    return LinearNDInterpolator(
        np.column_stack([lon, lat]), np.column_stack([rr.ravel(), cc.ravel()])
    )


def pin_public(data: Path, workers: int = 5) -> dict:
    """Select, place and fetch one window per usable public acquisition; write the pins."""
    from .inference import resolve

    table = _public(data)
    parents = pd.read_csv(data / MAPPING).set_index("XVIEW3_SCENENAME").ESA_SCENENAME
    dev = json.loads((data / "splits/candidate-grd-inputs.json").read_text())
    used = {acquisition_group(v["parent"]) for v in dev["windows"].values()}
    used |= {acquisition_group(v["parent"]) for v in dev["unavailable"].values()}
    geoid = grd.Geoid(grd.geoid_grid(data, dev.get("geoid"), True))
    pins: dict[str, Any] = dict(
        version=1,
        size=SIZE,
        selection=(
            "xView3 public acquisitions served by Planetary Computer as the identical ESA "
            "product and sharing no datatake with the GRD development or earlier test "
            "acquisitions; per acquisition, the lattice window holding the most reviewed vessel "
            "centres, placed through corrected control-point geolocation"
        ),
        sha256={PUBLIC: file_hash(data / PUBLIC), MAPPING: file_hash(data / MAPPING)},
        excluded={},
        windows={},
        tiles={},
        geoid=dev.get("geoid"),
    )
    plans = {}
    for alias, rows in sorted(table.groupby("scene_id")):
        parent = parents[alias]
        if acquisition_group(parent) in used:
            pins["excluded"][alias] = dict(parent=parent, reason="shares a datatake with GRD work")
            continue
        try:
            item = get_json(f"{STAC}/collections/{COLLECTION}/items/{parent.rsplit('_', 1)[0]}")
        except SourceError as exc:
            if not absent(exc):
                raise  # a network failure must never exclude an acquisition
            pins["excluded"][alias] = dict(parent=parent, reason="absent from Planetary Computer")
            continue
        if pc_asset(item, "vv")[0] != parent:
            pins["excluded"][alias] = dict(
                parent=parent, reason="Planetary Computer serves a different product version"
            )
            continue
        product = resolve(data, parent, True)
        inv = _inverse(product.gcps, geoid, product.width, product.height)
        vessels = rows[rows.is_vessel.eq(True)]
        pix = inv(np.column_stack([vessels.detect_lon, vessels.detect_lat]))
        pix = pix[np.isfinite(pix).all(axis=1)]
        col, row = grd.choose_window(
            np.rint(pix[:, 0]).astype(int),
            np.rint(pix[:, 1]).astype(int),
            product.width,
            product.height,
            SIZE,
        )
        plans[alias] = (parent, [col, row, SIZE, SIZE], product)

    def get(alias):
        parent, window, _ = plans[alias]
        return alias, with_retries(lambda: grd.fetch(data, alias, parent, window, root=ROOT))

    with ThreadPoolExecutor(workers) as pool:
        roots = dict(pool.map(get, sorted(plans)))
    names: set[str] = set()
    for alias, (parent, window, _) in sorted(plans.items()):
        rec = json.loads((roots[alias] / "receipt.json").read_text())
        geo = grd.Geolocation(rec["gcps"], geoid=geoid)
        col, row, w, h = window
        edge = np.r_[0:w:256, w - 1]
        rr = np.concatenate([np.zeros(edge.size), np.full(edge.size, h - 1), edge, edge])
        cc = np.concatenate([edge, edge, np.zeros(edge.size), np.full(edge.size, w - 1)])
        tiles = grd.tiles_for(*geo(rr + row, cc + col))
        names.update(tiles)
        lat = float(table[table.scene_id == alias].detect_lat.median())
        pins["windows"][alias] = dict(
            parent=parent,
            role="public_test",
            region=region(lat),
            window=window,
            files={k: v["sha256"] for k, v in rec["files"].items()},
            tiles=tiles,
        )
    known = dev["tiles"]
    for tile in sorted(names):
        if tile in known:
            pins["tiles"][tile] = known[tile]
            continue
        listing = grd.worldcover_listing(tile)
        if listing is not None:
            listing["sha256"] = file_hash(grd.worldcover_tile(data, listing, online=True))
        pins["tiles"][tile] = listing
    pins["created_utc"] = datetime.now(UTC).isoformat(timespec="seconds")
    write_json(data / PINS, pins)
    return pins


def load_pins(data: Path) -> dict:
    pins = json.loads((data / PINS).read_text())
    for path, digest in pins["sha256"].items():
        if file_hash(data / path) != digest:
            raise ValueError(f"{path} differs from the pinned public-test inputs")
    return pins


def window_labels(table: pd.DataFrame, alias: str, win, geo: reveal.Geometry) -> pd.DataFrame:
    """Reviewed public labels inside the window, placed by corrected geolocation."""
    d = table[table.scene_id == alias]
    pix = geo.pixel(geo.frame.xy(d.detect_lon.to_numpy(), d.detect_lat.to_numpy()))
    ok = np.isfinite(pix).all(axis=1)
    rows = np.where(ok, np.rint(pix[:, 0]), -1).astype(int)
    cols = np.where(ok, np.rint(pix[:, 1]), -1).astype(int)
    keep = (rows >= 0) & (rows < win.height) & (cols >= 0) & (cols < win.width)
    d = d[keep]
    dist = d.distance_from_shore_km.to_numpy(float)
    return pd.DataFrame(
        dict(
            review_id=d.detect_id.to_numpy(),
            row=rows[keep],
            col=cols[keep],
            target=d.is_vessel.map({True: "vessel", False: "non_vessel"})
            .fillna("unknown")
            .to_numpy(),
            annotation_source=d.source.to_numpy(),
            shore_km=np.where((dist >= 0) & (dist < 9999), dist, np.nan),
            domain="outside_water_search",
            owi=-32768,
            worldcover=0,
        )
    )


def _window(data: Path, pins: dict, alias: str, online: bool):
    from .grd_review import GrdWindow

    return GrdWindow(data, pins, alias, online, root=ROOT)


def _scan_one(args) -> dict:
    """Scan one window, record the label-response check, and score the chip CNN."""
    import torch

    from .candidate_priority import scores
    from .candidates import water_domain
    from .chip_ranker import blend_fields, chips, cnn_logits, network
    from .grd_review import label_response

    data, pins, alias, online, cache = args
    torch.set_num_threads(2)
    table = _public(data)
    win = _window(data, pins, alias, online)
    vv, vh = win.sigma0()
    cover, fallback = win.water()
    geo = reveal.Geometry(win)
    labels = window_labels(table, alias, win, geo)
    scan = scan_grid(
        win.scene(),
        labels,
        grd.ArrayBand(vv),
        grd.ArrayBand(vh),
        grd.ArrayBand(fallback),
        [grd.ArrayBand(cover)],
        False,
        lonlat=win.lonlat,
    )
    # Frozen scores: v3 trees, then the chip CNN on v3's pre-filtered peaks.
    v3 = json.loads((data / FROZEN["v3"]).read_text())
    chip = json.loads((data / FROZEN["chip"]).read_text())
    c = scan.candidates
    c["review_score"] = scores(c, v3["priority"]) if len(c) else []
    kept = np.flatnonzero(c.review_score.to_numpy() >= chip["prefilter"]["cut"])
    net = network()
    weights = (data / FROZEN["chip"]).parent / chip["weights"]["file"]
    net.load_state_dict(torch.load(weights, weights_only=True, map_location="cpu"))
    water = water_domain(cover, fallback)[1]
    logits = cnn_logits(
        net, chips(np.stack([vv, vh]), water, c.row.to_numpy()[kept], c.col.to_numpy()[kept])
    )
    c = blend_fields(c, logits, kept)
    vessel = scan.labels[scan.labels.target == "vessel"]
    check = label_response((vv, vh), vessel.row.to_numpy(), vessel.col.to_numpy())
    dest = cache / alias
    dest.mkdir(parents=True, exist_ok=True)
    c.to_parquet(dest / "candidates.parquet", index=False)
    scan.labels.to_parquet(dest / "labels.parquet", index=False)
    meta = dict(
        version=SCAN_VERSION,
        files=pins["windows"][alias]["files"],
        model_sha256={k: file_hash(data / v) for k, v in FROZEN.items()},
        area_km2=scan.area,
        scene=json.loads(scan.scene.model_dump_json()),
        label_response=check,
    )
    write_json(dest / "scan.json", meta)
    return dict(alias=alias, labels=len(scan.labels), peaks=len(c))


def scans(data: Path, pins: dict, online: bool, workers: int) -> dict[str, Scan]:
    cache = data / SCAN_CACHE
    models = {k: file_hash(data / v) for k, v in FROZEN.items()}

    def fresh(alias):
        meta = cache / alias / "scan.json"
        if not meta.is_file():
            return False
        m = json.loads(meta.read_text())
        return (
            m["version"] == SCAN_VERSION
            and m["files"] == pins["windows"][alias]["files"]
            and m["model_sha256"] == models
        )

    todo = [a for a in sorted(pins["windows"]) if not fresh(a)]
    if todo:
        with ProcessPoolExecutor(workers) as pool:
            list(pool.map(_scan_one, [(data, pins, a, online, cache) for a in todo]))
    out = {}
    for alias in sorted(pins["windows"]):
        meta = json.loads((cache / alias / "scan.json").read_text())
        out[alias] = Scan(
            Scene.model_validate(meta["scene"]),
            pd.read_parquet(cache / alias / "candidates.parquet"),
            pd.read_parquet(cache / alias / "labels.parquet"),
            meta["area_km2"],
        )
    return out


def run(data: Path, out: Path, online: bool = False) -> dict:
    from .chip_ranker import field
    from .grd_review import Pool, report, tradeoff

    if not (data / PINS).is_file():
        if not online:
            raise ValueError("public-test inputs are not pinned yet; run with --online")
        pin_public(data)
    pins = load_pins(data)
    frozen = {k: json.loads((data / v).read_text()) for k, v in FROZEN.items()}
    workers = max(1, min(6, (os.cpu_count() or 2) // 2))
    all_scans = scans(data, pins, online, workers)
    out.mkdir(parents=True, exist_ok=True)

    # Label placement check, pooled over windows (weighted by vessels).
    cache = data / SCAN_CACHE
    checks = {
        a: json.loads((cache / a / "scan.json").read_text())["label_response"] for a in all_scans
    }
    n = np.array([c["labels"] for c in checks.values()], float)
    hit = np.array(
        [c.get("brightest_within_50m", {}).get("within_20m", 0) for c in checks.values()]
    )
    placement = dict(
        windows=len(checks),
        vessels_checked=int(n.sum()),
        brightest_within_20m_pooled=float((hit * n).sum() / n.sum()),
        brightest_within_20m_median_window=float(np.median(hit[n > 0])),
        reference="validation labels in the native grid: median window 55%",
    )

    specs = {
        "contrast": frozen["contrast"],
        "v3": frozen["v3"],
        "chip": frozen["chip"],
        "cnn_alone": dict(
            recall_field=field(0.0),
            recall_cut=frozen["chip"]["validation_trials"][field(0.0)]["recall"]["threshold"],
            budget_field=field(0.0),
            budget_cut=frozen["chip"]["validation_trials"][field(0.0)]["budget"]["threshold"],
        ),
    }
    groups: dict[str, list[Scan]] = {"all": list(all_scans.values())}
    for alias, s in all_scans.items():
        groups.setdefault(pins["windows"][alias]["region"], []).append(s)
    summary: dict[str, Any] = dict(
        acquisitions=len(all_scans),
        excluded=pins["excluded"],
        label_placement=placement,
        models={k: v for k, v in FROZEN.items()},
        results={},
    )
    for name, scans_ in groups.items():
        pool = Pool(scans_)
        summary["results"][name] = {
            m: {k: v for k, v in report(pool, spec).items() if k != "per_acquisition"}
            for m, spec in specs.items()
        }
    # Per-acquisition results for the frozen chip ranker and v3.
    summary["per_acquisition"] = {
        m: report(Pool(groups["all"]), specs[m])["per_acquisition"] for m in ("v3", "chip")
    }
    write_json(out / "summary.json", summary)
    pool = Pool(groups["all"])
    curves = {
        m: [
            (p["additional_reviews_per_100km2"], p["recall_all"])
            for p in tradeoff(pool, specs[m]["recall_field"])
        ]
        for m in ("contrast", "v3", "cnn_alone", "chip")
    }
    frozen_points = {
        m: {q: summary["results"]["all"][m][q] for q in ("recall", "budget")} for m in specs
    }
    write_json(out / "curves.json", dict(curves=curves, frozen=frozen_points))
    figure(curves, frozen_points, summary, out / "public_test.png")
    return summary


STYLE = {
    "contrast": ("Radar contrast only", "#8d8c86", (0, (1, 2))),
    "v3": ("v3: 14 peak features", "#2a78d6", (0, (5, 2))),
    "cnn_alone": ("CNN on image patches alone", "#eb6834", (0, (8, 2, 1, 2))),
    "chip": ("Frozen chip ranker (CNN with v3)", "#1baf7a", "-"),
}


def figure(curves: dict, frozen: dict, summary: dict, path: Path) -> None:
    from matplotlib.figure import Figure

    ink, muted, surface = "#0b0b0b", "#52514e", "#fcfcfb"
    fig = Figure(figsize=(7.5, 4.6), layout="constrained", facecolor=surface)
    ax = fig.subplots()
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
    for name, (label, color, style) in STYLE.items():
        pts = [(x, y) for x, y in curves[name] if x > 0]
        ax.plot(*zip(*pts, strict=True), color=color, lw=2, ls=style, label=label)
        for q, marker in (("recall", "o"), ("budget", "s")):
            m = frozen[name][q]
            ax.plot(
                m["additional_reviews_per_100km2"],
                m["recall_all"],
                marker=marker,
                ms=7,
                color=color,
                mec=surface,
                mew=2,
                ls="none",
            )
    r = summary["results"]["all"]["chip"]["recall"]
    ax.set_xscale("log")
    ax.set_xlim(1, 2000)
    ax.set_ylim(0, 1.02)
    ax.set_title(
        f"xView3 public partition, untouched: {summary['acquisitions']} acquisitions, "
        f"{r['reviewed_vessels']:,} reviewed vessels\n"
        "(markers: frozen cutoffs; ● high-recall queue, ■ budget queue)",
        color=ink,
        fontsize=9.5,
        loc="left",
    )
    ax.set_xlabel("additional alerts per 100 km² of searched water", color=ink, fontsize=9)
    ax.set_ylabel("share of reviewed vessels credited", color=ink, fontsize=9)
    ax.text(300, 0.875, "90% recall", color=muted, fontsize=7.5)
    ax.text(5.3, 0.03, "5 alerts / 100 km²", color=muted, fontsize=7.5)
    ax.legend(loc="lower right", fontsize=7.5, frameon=False)
    fig.savefig(path, dpi=150, facecolor=surface)
