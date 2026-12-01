"""Coastal candidate generation, ranked review and whole-acquisition evaluation."""

from __future__ import annotations

import json
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
import rasterio
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform
from rasterio.windows import Window
from scipy.ndimage import maximum_filter, uniform_filter
from scipy.spatial import cKDTree

from ..data.catalog import Scene, xview_scenes
from ..data.download import download, file_hash
from ..data.imagery import XViewReader
from ..data.storage import write_json
from ..data.training import TrainingSet
from . import cfar

ADRIATIC = "fe6a8d80fb5ebb8ev"
NORTH_SEA = "fc2f57371370c521v"
PROPOSAL_FLOOR = 2.25
RECALL_TARGET = 0.90
# An engineering review-capacity assumption, reported separately from the recall target.
REVIEW_BUDGET = 5.0  # additional alerts per 100 km²
FEATURES = [
    "vv_point",
    "vh_point",
    "vv_patch",
    "vh_patch",
    "vv_db",
    "vh_db",
    "local_vv_db",
    "local_vh_db",
    "bright_extent",
    "elongation",
    "signal_fraction",
    "mapped_water",
    "water_fraction",
    "neighbours_200m",
]
BASE = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v100/2020/map/"


def worldcover(data: Path, pins: dict, tile: str, online: bool) -> Path | None:
    pin = pins["tiles"][tile]
    if pin is None:  # no object in the publisher's tile catalogue for this grid cell
        return None
    name = f"ESA_WorldCover_10m_2020_v100_{tile}_Map.tif"
    if name != pin["file"]:
        raise ValueError(f"unexpected WorldCover file for {tile}")
    path = data / "raw/worldcover-2020-v100" / name
    if path.exists() or online:
        return download(BASE + name, path, pin["size"], checksum=("sha256", pin["sha256"]))
    raise ValueError(f"missing pinned {name}; use --online to fetch WorldCover")


def water_domain(cover: np.ndarray, owi: np.ndarray):
    water = np.where(cover != 0, cover == 80, owi == 0)
    # Retain quays and minor gaps within a 100 m square half-width from mapped water.
    return water, maximum_filter(water, size=21, mode="constant")


def contrast(bands, water, search):
    finite = np.isfinite(bands).all(axis=0)
    reference = finite & water
    cfg = cfar.Settings()
    count = np.rint(cfar.ring_sum(reference, cfg))
    mixed = count < 0.35 * (25**2 - 9**2)
    all_count = np.rint(cfar.ring_sum(finite, cfg))
    denom = np.where(mixed, all_count, count)
    support = search & finite & (denom >= 0.35 * (25**2 - 9**2))
    nearby = finite & search
    n3 = np.maximum(1, np.rint(uniform_filter(nearby.astype("float32"), 3, mode="constant") * 9))
    features = []
    for band in bands:
        power = np.power(10.0, np.where(finite, band, -np.inf) / 10.0)
        ring = cfar.ring_sum(np.where(reference, power, 0), cfg)
        if (mixed & support).any():
            ring = np.where(mixed, cfar.ring_sum(power, cfg), ring)
        inv = np.divide(denom, ring, out=np.zeros_like(power), where=support & (ring > 0))
        single = power * inv
        smooth = uniform_filter(np.where(nearby, power, 0), 3, mode="constant") * 9 / n3 * inv
        features.append((single, smooth))
    point0, patch0 = features[0]
    point1, patch1 = features[1]
    score = np.maximum(np.maximum(point0, point1) * 0.45, np.maximum(patch0, patch1))
    hits = support & (score >= PROPOSAL_FLOOR) & (score == maximum_filter(score, 7))
    return hits, score, (point0, point1, patch0, patch1), support


def labels_for(ds: TrainingSet, scene: Scene, shore: pd.Series) -> pd.DataFrame:
    rows = []
    for e in ds.examples(ds.manifest.split(scene.id)):
        if e.scene != scene.id:
            continue
        assert e.window and e.center_xy
        x, y = e.center_xy
        distance = shore[e.id]
        rows.append(
            (
                e.id,
                e.window.row + y,
                e.window.col + x,
                {True: "vessel", False: "non_vessel", None: "unknown"}[e.presence],
                e.annotation_source,
                distance if 0 <= distance < 9999 else np.nan,
            )
        )
    if not rows:
        raise ValueError(f"missing reviewed labels for {scene.alias}")
    return pd.DataFrame(
        rows, columns=["review_id", "row", "col", "target", "annotation_source", "shore_km"]
    )


@dataclass
class Scan:
    scene: Scene
    candidates: pd.DataFrame
    labels: pd.DataFrame
    area: float


def scan(ds, scene, shore, pins, online):
    ds.verify_xview_bands(scene.alias)
    labels = labels_for(ds, scene, shore)
    labels["domain"] = "outside_water_search"
    labels["owi"] = -32768
    labels["worldcover"] = 0
    with ExitStack() as stack:
        reader = XViewReader(ds.data)
        polarizations: tuple[Literal["VV"], Literal["VH"]] = ("VV", "VH")
        vv, vh = (stack.enter_context(reader.asset(scene.id, b)).dataset for b in polarizations)
        if (
            vv.transform != vh.transform
            or vv.shape != vh.shape
            or vv.crs != vh.crs
            or vv.res != (10, 10)
            or vv.crs.linear_units != "metre"
        ):
            raise ValueError("candidate evaluation requires aligned 10 m projected radar")

        def warped(path):
            src = stack.enter_context(rasterio.open(path))
            return stack.enter_context(
                WarpedVRT(
                    src,
                    crs=vv.crs,
                    transform=vv.transform,
                    width=vv.width,
                    height=vv.height,
                    resampling=Resampling.nearest,
                )
            )

        op = Path(vv.name).with_name("owiMask.tif")
        if file_hash(op) != pins["owi_sha256"][scene.alias]:
            raise ValueError("ocean mask checksum mismatch")
        owi = warped(op)
        covers = [
            warped(path)
            for t in pins["scenes"][scene.alias]
            if (path := worldcover(ds.data, pins, t, online)) is not None
        ]
        return scan_grid(scene, labels, vv, vh, owi, covers, False)


def patch_features(bands, water, rows, cols):
    # All peaks see the same 11 x 11 neighbourhood, including at a raster boundary.
    pad = np.pad(bands, ((0, 0), (5, 5), (5, 5)), constant_values=np.nan)
    rr, cc = np.mgrid[-5:6, -5:6]
    patches = pad[:, rows[:, None, None] + rr + 5, cols[:, None, None] + cc + 5]
    med = np.nanmedian(patches, axis=(2, 3))
    excess = np.maximum(0, np.nan_to_num(patches - med[:, :, None, None], nan=0).max(axis=0) - 4)
    weight = excess / np.maximum(excess.sum(axis=(1, 2), keepdims=True), 1e-5)

    def moment(v):
        return (weight * v).sum(axis=(1, 2))

    x = cc - moment(cc)[:, None, None]
    y = rr - moment(rr)[:, None, None]
    xx, yy, xy = moment(x * x), moment(y * y), moment(x * y)
    anisotropy = np.hypot(xx - yy, 2 * xy) / np.maximum(xx + yy, 1e-5)
    wpad = np.pad(water, 5)
    water_fraction = wpad[rows[:, None, None] + rr + 5, cols[:, None, None] + cc + 5].mean(
        axis=(1, 2)
    )
    return [
        med[0],
        med[1],
        xx + yy,
        anisotropy,
        (excess > 0).mean(axis=(1, 2)),
        water[rows, cols],
        water_fraction,
    ]


def scan_grid(scene, labels, vv, vh, owi, covers, rtc, side=1024, lonlat=None):
    """Scan aligned bands. ``lonlat(rows, cols)`` geolocates grids without an affine transform."""
    area = 0
    parts = []
    # Account for the 10-pixel mask, background ring and maximum filter.
    halo = 26
    for y in range(0, vv.height, side):
        for x in range(0, vv.width, side):
            bottom, right = min(y + side, vv.height), min(x + side, vv.width)
            y0, x0 = max(0, y - halo), max(0, x - halo)
            win = Window(
                x0, y0, min(right + halo, vv.width) - x0, min(bottom + halo, vv.height) - y0
            )
            region = labels[
                (labels.row >= y) & (labels.row < bottom) & (labels.col >= x) & (labels.col < right)
            ]
            iy, ix = region.row.to_numpy() - y0, region.col.to_numpy() - x0
            ow = (
                owi.read(1, window=win, out_dtype="int16")
                if owi is not None
                else np.full((int(win.height), int(win.width)), -32768, dtype="int16")
            )
            cover = np.zeros(ow.shape, dtype="uint8")
            for layer in covers:
                c = layer.read(1, window=win)
                np.copyto(cover, c, where=c != 0)
            labels.loc[region.index, "owi"] = ow[iy, ix]
            labels.loc[region.index, "worldcover"] = cover[iy, ix]
            water, search = water_domain(cover, ow)
            if not search.any():
                continue
            bands = np.stack(
                [
                    r.read(1, window=win, masked=True, out_dtype="float32").filled(np.nan)
                    for r in (vv, vh)
                ]
            )
            if rtc:
                good = np.isfinite(bands) & (bands > 0)
                bands = 10 * np.log10(bands, where=good, out=np.full_like(bands, np.nan))
            hit, score, features, eligible = contrast(bands, water, search)
            core = np.s_[y - y0 : bottom - y0, x - x0 : right - x0]
            r, c = np.where(hit[core])
            ir, ic = r + y - y0, c + x - x0
            if len(r):
                vals = [a[ir, ic] for a in (*features, *bands)]
                vals.extend(patch_features(bands, water, ir, ic))
                parts.append(
                    pd.DataFrame(
                        dict(
                            row=r + y,
                            col=c + x,
                            score=score[ir, ic],
                            **dict(zip(FEATURES[:-1], vals, strict=True)),
                        )
                    )
                )
            area += int(eligible[core].sum())
            labels.loc[region.index, "domain"] = np.select(
                [~np.isfinite(bands[:, iy, ix]).all(axis=0), ~search[iy, ix], ~eligible[iy, ix]],
                ["missing_radar", "outside_water_search", "insufficient_water_background"],
                default="scored",
            )
    all_peaks = (
        pd.concat(parts, ignore_index=True)
        if parts
        else pd.DataFrame(columns=["row", "col", "score", *FEATURES[:-1]])
    )
    points = [
        (int(r), int(c), float(s), i)
        for i, (r, c, s) in enumerate(
            all_peaks[["row", "col", "score"]].itertuples(index=False, name=None)
        )
    ]
    cand = all_peaks.iloc[[p[3] for p in cfar.suppress(points, 8)]].reset_index(drop=True)
    cand["neighbours_200m"] = (
        cKDTree(cand[["row", "col"]]).query_ball_point(cand[["row", "col"]], 20, return_length=True)
        - 1
        if len(cand)
        else []
    )
    cand["candidate_id"] = [f"{scene.alias}-v2-{i:07d}" for i in range(len(cand))]
    if len(cand) and lonlat is not None:
        cand["lon"], cand["lat"] = lonlat(cand.row.to_numpy(), cand.col.to_numpy())
    elif len(cand):
        xs, ys = rasterio.transform.xy(vv.transform, cand.row, cand.col, offset="center")
        cand["lon"], cand["lat"] = transform(vv.crs, "EPSG:4326", xs, ys)
    else:
        cand["lon"], cand["lat"] = [], []
    labels["scored"] = labels.domain == "scored"
    cand["scene"] = scene.id
    cand["acquired_start_utc"] = scene.time.start.isoformat()
    cand["acquired_end_utc"] = scene.time.end.isoformat()
    return Scan(scene, cand, labels, area * 0.0001)


def evaluate(s: Scan, threshold: float, field: str = "score"):
    c = s.candidates.loc[s.candidates[field] >= threshold].copy()
    labels = s.labels.copy()
    cfar.associate(labels, c, 20.0)
    vessel = labels.target == "vessel"
    found = labels.outcome == "matched_vessel"
    near = vessel & (labels.shore_km <= 2)
    positive = int(vessel.sum())
    true = int(found.sum())
    known = int((c.outcome == "reviewed_non_vessel").sum())
    pending = int(c.outcome.isin(["unassociated", "reviewed_unknown"]).sum())

    def rate(n):
        return 100 * n / s.area if s.area else None

    m = dict(
        threshold=threshold,
        reviewed_vessels=positive,
        found=true,
        recall_all=true / positive if positive else None,
        scored_vessels=int((vessel & labels.scored).sum()),
        area_km2=s.area,
        nearshore_found=int((found & near).sum()),
        nearshore_vessels=int(near.sum()),
        unknown_shore_distance=int((vessel & labels.shore_km.isna()).sum()),
        assigned_within_50m=int(((c.outcome == "matched_vessel") & (c.distance_m <= 50)).sum()),
        candidates=len(c),
        known_false=known,
        unresolved=pending,
        known_false_per_100km2=rate(known),
        additional_reviews_per_100km2=rate(known + pending),
    )
    return m, labels, c


def operating_points(scan, field):
    # Recall is monotone as peaks are added. Choose the smallest validation prefix
    # satisfying recall, and independently the largest prefix within the alert budget.
    if scan.area <= 0 or not scan.labels.target.eq("vessel").any():
        raise ValueError("validation needs scored area and reviewed vessels")
    values = np.unique(scan.candidates[field].to_numpy())[::-1]
    if not len(values):
        raise ValueError("validation scan has no candidate peaks")
    values = np.r_[np.nextafter(values[0], np.inf), values]
    memo = {}

    def at(i):
        if i not in memo:
            memo[i] = evaluate(scan, float(values[i]), field)[0]
        return memo[i]

    def first(predicate):
        lo, hi = 0, len(values) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if predicate(at(mid)):
                hi = mid
            else:
                lo = mid + 1
        return lo

    hit = first(lambda m: m["recall_all"] >= RECALL_TARGET)
    if at(hit)["recall_all"] < RECALL_TARGET:
        maximum = at(hit)["found"]
        hit = first(lambda m: m["found"] >= maximum)
    over = first(lambda m: m["additional_reviews_per_100km2"] > REVIEW_BUDGET)
    limited = over - 1 if at(over)["additional_reviews_per_100km2"] > REVIEW_BUDGET else over
    return dict(field=field, recall=at(hit), budget=at(max(0, limited)))


def fit_policy(training, validation, out, provenance):
    from ..data.contracts import acquisition_group
    from .candidate_priority import fit, scores

    groups = [acquisition_group(s.scene.id) for s in [*training, validation]]
    tests = [acquisition_group(parent) for parent in provenance["evaluation"]]
    if len(set(groups + tests)) != len(groups + tests):
        raise ValueError("candidate evaluation repeats an acquisition group")
    priority, examples = fit(training, FEATURES)
    validation.candidates["review_score"] = scores(validation.candidates, priority)
    trials = [operating_points(validation, f) for f in ("score", "review_score")]

    def selection(trial):
        m = trial["recall"]
        return (max(0, RECALL_TARGET - m["recall_all"]), m["additional_reviews_per_100km2"])

    high = min(trials, key=selection)
    limited = max(
        trials, key=lambda t: (t["budget"]["found"], -t["budget"]["additional_reviews_per_100km2"])
    )
    freeze = dict(
        version=2,
        recall_target=RECALL_TARGET,
        additional_reviews_budget_per_100km2=REVIEW_BUDGET,
        recall_field=high["field"],
        recall_cut=high["recall"]["threshold"],
        budget_field=limited["field"],
        budget_cut=limited["budget"]["threshold"],
        priority=priority,
        validation_trials=trials,
        **provenance,
    )
    write_json(out / "frozen.json", freeze)
    examples.to_csv(out / "priority_training_examples.csv", index=False)
    return freeze


def export(s, frozen, dest):
    from .candidate_priority import scores

    if s.scene.origin.product != frozen["product"]:
        raise ValueError("frozen priority model requires its original radar product")
    dest.mkdir()
    all_c = s.candidates
    all_c["review_score"] = scores(all_c, frozen["priority"])
    m, labels, active = evaluate(s, frozen["recall_cut"], frozen["recall_field"])
    budget, _, _ = evaluate(s, frozen["budget_cut"], frozen["budget_field"])
    all_c = all_c.assign(
        active=all_c[frozen["recall_field"]] >= frozen["recall_cut"],
        priority_queue=all_c[frozen["budget_field"]] >= frozen["budget_cut"],
    )
    all_c = all_c.sort_values(
        ["priority_queue", "active", "review_score", "candidate_id"],
        ascending=[False, False, False, True],
    )
    all_c = all_c.merge(
        active[["candidate_id", "outcome", "review_id", "distance_m"]],
        on="candidate_id",
        how="left",
        validate="one_to_one",
        sort=False,
    )
    all_c["outcome"] = all_c.outcome.fillna("outside_recall_queue")
    all_c["radar_product"] = frozen["product"]
    all_c.to_parquet(dest / "candidates.parquet", index=False)
    all_c[all_c.active | all_c.priority_queue].to_csv(dest / "review_queue.csv", index=False)
    labels.to_csv(dest / "reviewed_labels.csv", index=False)
    m["retained_proposals"] = len(all_c)
    m["recall_target_met"] = m["recall_all"] >= RECALL_TARGET
    m["review_budget_met"] = m["additional_reviews_per_100km2"] <= REVIEW_BUDGET
    m["budget_queue"] = budget
    m["excluded_vessels"] = (
        labels.loc[labels.target.eq("vessel") & ~labels.scored, "domain"].value_counts().to_dict()
    )
    ceiling = evaluate(s, PROPOSAL_FLOOR)[0]["found"]
    m["reviewed_vessels_with_retained_peak"] = ceiling
    m["misses_due_to_queue_cut"] = ceiling - m["found"]
    m["missed_even_in_permissive_pool"] = m["scored_vessels"] - ceiling
    write_json(dest / "metrics.json", m)
    return m


def run(data: Path, out: Path, online: bool = False) -> dict:
    config = data / "splits/candidate-v2-inputs.json"
    pins = json.loads(config.read_text())
    scenes = {s.alias: s for s in xview_scenes(data).values()}
    with TrainingSet(data, "xview3") as ds:
        # TrainingSet verifies this same label file when building its index.
        shore = (
            pd.read_csv(
                data / "raw/xview3/validation.csv", usecols=["detect_id", "distance_from_shore_km"]
            )
            .set_index("detect_id")
            .distance_from_shore_km
        )

        def read(alias):
            return scan(ds, scenes[alias], shore, pins, online)

        train = read(cfar.LAGOS)
        val = read(ADRIATIC)
        freeze = fit_policy(
            [train],
            val,
            out,
            dict(
                product="xview3-db-10m",
                training_manifest_sha256=ds.manifest_sha256,
                coastal_inputs_sha256=file_hash(config),
                development=[train.scene.id, val.scene.id],
                evaluation=[scenes[NORTH_SEA].id],
            ),
        )
        metrics = {}
        for name, s in (("lagos", train), ("adriatic", val)):
            metrics[name] = export(s, freeze, out / name)
        metrics["north-sea"] = export(read(NORTH_SEA), freeze, out / "north-sea")
    write_json(out / "summary.json", metrics)
    return metrics
