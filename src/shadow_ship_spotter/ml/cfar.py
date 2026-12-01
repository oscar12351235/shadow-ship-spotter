"""Tiled two-channel cell-averaging CFAR and point-level Lagos pilot evaluation."""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform
from rasterio.windows import Window
from scipy.ndimage import maximum_filter, uniform_filter
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import min_weight_full_bipartite_matching
from scipy.spatial import cKDTree

from ..data.catalog import xview_scenes
from ..data.download import file_hash
from ..data.imagery import XViewReader
from ..data.storage import write_json
from ..data.training import TrainingSet

LAGOS = "b1844cde847a3942v"
MASK_SHA256 = "08532213d61f37275d49d959f3e6cfa3e2ebef4c204b6f84b725175aa99ce62b"


@dataclass(frozen=True)
class Settings:
    reference_radius_px: int = 12
    guard_radius_px: int = 4
    reference_fraction: float = 0.75
    power_ratio: float = 15.0
    peak_radius_px: int = 3
    suppression_radius_px: int = 8
    match_radius_m: float = 200.0


Peak = tuple[int, int, float, int]  # native row, column, linear power ratio, channel index


def ring_sum(a: np.ndarray, settings: Settings) -> np.ndarray:
    def square(radius):
        side = 2 * radius + 1
        return uniform_filter(a, side, mode="constant", output=np.float64) * side**2

    return square(settings.reference_radius_px) - square(settings.guard_radius_px)


def detect_tile(bands: np.ndarray, sea: np.ndarray, cfg: Settings):
    """Return scores and support on the native grid. Nodata and land never train the ring."""
    valid = sea & np.all(np.isfinite(bands), axis=0)
    count = np.rint(ring_sum(valid, cfg))
    ring_area = (2 * cfg.reference_radius_px + 1) ** 2 - (2 * cfg.guard_radius_px + 1) ** 2
    eligible = valid & (count >= cfg.reference_fraction * ring_area)
    best = np.zeros(sea.shape, dtype=np.float32)
    winner = np.zeros(sea.shape, dtype=np.uint8)
    for i, band in enumerate(bands):
        # xView3 backscatter is in dB. Average clutter in linear power units.
        power = np.power(10.0, np.where(valid, band, -np.inf) / 10.0)
        background_sum = ring_sum(power, cfg)
        ratio = np.divide(
            power * count,
            background_sum,
            where=eligible & (background_sum > 0),
            out=np.zeros_like(best),
        )
        winner[ratio > best] = i
        np.maximum(best, ratio, out=best)
    peaks = (best >= cfg.power_ratio) & (best == maximum_filter(best, 2 * cfg.peak_radius_px + 1))
    return peaks, best, winner, eligible


def suppress(peaks: list[Peak], radius: int) -> list[Peak]:
    """Greedy Euclidean suppression, including across tile boundaries and equal-score plateaus."""
    buckets: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    keep = []
    for row, col, score, band in sorted(peaks, key=lambda p: (-p[2], p[0], p[1])):
        gy, gx = row // radius, col // radius
        if any(
            (row - y) ** 2 + (col - x) ** 2 <= radius**2
            for by in range(gy - 1, gy + 2)
            for bx in range(gx - 1, gx + 2)
            for y, x in buckets.get((by, bx), ())
        ):
            continue
        buckets[gy, gx].append((row, col))
        keep.append((row, col, score, band))
    return keep


def assign(labels: np.ndarray, candidates: np.ndarray, radius: float):
    """Maximum-cardinality one-to-one matching, then minimum total Euclidean distance."""
    if not len(labels) or not len(candidates):
        return []
    neighbours = cKDTree(candidates).query_ball_point(labels, radius)
    n, m = len(labels), len(candidates)
    rows, cols, costs = list(range(n)), list(range(m, m + n)), [1 + (n + 1) * (radius + 1)] * n
    for i, group in enumerate(neighbours):
        for j in group:
            rows.append(i)
            cols.append(j)
            costs.append(1 + float(np.linalg.norm(labels[i] - candidates[j])))
    graph = coo_matrix((costs, (rows, cols)), shape=(n, m + n)).tocsr()
    r, c = min_weight_full_bipartite_matching(graph)
    return [
        (int(i), int(j), float(np.linalg.norm(labels[i] - candidates[j])))
        for i, j in zip(r, c, strict=True)
        if j < m
    ]


def associate(labels: pd.DataFrame, candidates: pd.DataFrame, radius: float) -> None:
    coords = ["row", "col"]
    labels["outcome"] = "excluded_from_scoring"
    candidates["outcome"] = "unassociated"
    candidates["review_id"] = ""
    candidates["distance_m"] = np.nan
    labels["candidate_id"] = ""
    for label, unmatched, matched in [
        ("vessel", "missed", "matched_vessel"),
        ("non_vessel", "no_candidate", "reviewed_non_vessel"),
        ("unknown", "no_candidate", "reviewed_unknown"),
    ]:
        subset = labels.loc[labels.scored & (labels.target == label)]
        remaining = candidates.loc[candidates.outcome == "unassociated"]
        labels.loc[subset.index, "outcome"] = unmatched
        for i, j, distance in assign(
            subset[coords].to_numpy(), remaining[coords].to_numpy(), radius
        ):
            li, ci = subset.index[i], remaining.index[j]
            labels.loc[li, ["outcome", "candidate_id"]] = [
                matched,
                candidates.at[ci, "candidate_id"],
            ]
            candidates.loc[ci, ["outcome", "review_id", "distance_m"]] = [
                matched,
                labels.at[li, "review_id"],
                distance * 10,
            ]


def _scan(vv, vh, mask, labels, cfg, tile_size):
    peaks: list[Peak] = []
    area = 0
    height, width = vv.shape
    halo = cfg.reference_radius_px + cfg.peak_radius_px
    labels["scored"] = False
    labels["domain"] = "outside_ocean_mask"
    for y in range(0, height, tile_size):
        for x in range(0, width, tile_size):
            bottom, right = min(y + tile_size, height), min(x + tile_size, width)
            y0, x0 = max(0, y - halo), max(0, x - halo)
            window = Window(x0, y0, min(width, right + halo) - x0, min(height, bottom + halo) - y0)
            sea = mask.read(1, window=window, masked=True).filled(255) == 0
            if not sea.any():
                continue
            bands = np.stack(
                [
                    r.read(1, window=window, out_dtype="float32", masked=True).filled(np.nan)
                    for r in (vv, vh)
                ]
            )
            hits, scores, band, eligible = detect_tile(bands, sea, cfg)
            core = np.s_[y - y0 : bottom - y0, x - x0 : right - x0]
            rr, cc = np.where(hits[core])
            peaks.extend(
                zip(
                    (rr + y).tolist(),
                    (cc + x).tolist(),
                    scores[core][rr, cc].tolist(),
                    band[core][rr, cc].tolist(),
                    strict=True,
                )
            )
            area += int(eligible[core].sum())
            group = labels[
                (labels.row >= y) & (labels.row < bottom) & (labels.col >= x) & (labels.col < right)
            ]
            iy, ix = group.row.to_numpy() - y0, group.col.to_numpy() - x0
            labels.loc[group.index, "scored"] = eligible[iy, ix]
            labels.loc[group.index, "domain"] = np.select(
                [~sea[iy, ix], ~np.isfinite(bands[:, iy, ix]).all(axis=0), ~eligible[iy, ix]],
                ["outside_ocean_mask", "missing_band_data", "insufficient_reference_water"],
                default="scored",
            )
    return suppress(peaks, cfg.suppression_radius_px), area


def _overlay(path, src, candidates, labels):
    fig = Figure(figsize=(15, 7), layout="constrained")
    whole, close = fig.subplots(1, 2)
    small = src.read(
        1,
        out_shape=(800, round(800 * src.width / src.height)),
        masked=True,
        out_dtype="float32",
        resampling=Resampling.nearest,
    )
    whole.imshow(
        small, cmap="gray", vmin=-28, vmax=0, extent=(-0.5, src.width - 0.5, src.height - 0.5, -0.5)
    )
    # Show the most populated 1024-pixel bin of reviewed, scored vessels.
    vessels = labels[labels.scored & (labels.target == "vessel")]
    places = Counter(zip(vessels.row // 1024, vessels.col // 1024, strict=True))
    gy, gx = min(places, key=lambda p: (-places[p], p)) if places else (0, 0)
    y, x = gy * 1024, gx * 1024
    w, h = min(1024, src.width - x), min(1024, src.height - y)
    close.imshow(
        src.read(1, window=Window(x, y, w, h), masked=True, out_dtype="float32"),
        cmap="gray",
        vmin=-28,
        vmax=0,
        extent=(x - 0.5, x + w - 0.5, y + h - 0.5, y - 0.5),
    )
    for ax, size in [(whole, 7), (close, 40)]:
        for category, color, marker, title in [
            ("matched_vessel", "#36c772", "o", "Matched vessel"),
            ("reviewed_non_vessel", "#ff703b", "x", "Reviewed non-vessel"),
            ("unassociated", "#e1a62b", ".", "Unassociated candidate"),
            ("reviewed_unknown", "#9e78da", "+", "Unknown class"),
            ("missed", "#49cfff", "+", "Missed vessel"),
            ("excluded_from_scoring", "#bf8fd9", "1", "Vessel outside scored area"),
        ]:
            frame = (
                labels[labels.target == "vessel"]
                if category in {"missed", "excluded_from_scoring"}
                else candidates
            )
            data = frame.loc[frame.outcome == category]
            if data.empty:
                continue
            ax.scatter(
                data.col,
                data.row,
                s=size,
                marker=marker,
                label=title,
                color=color,
                facecolors="none" if marker == "o" else color,
                linewidths=0.8,
            )
        ax.set_xlabel("Native image column")
        ax.set_ylabel("Native image row")
    whole.set(xlim=(0, src.width), ylim=(src.height, 0), title="Lagos acquisition")
    whole.add_patch(Rectangle((x, y), w, h, fill=False, color="white", linewidth=1.2))
    close.set(xlim=(x, x + w), ylim=(y + h, y), title="Area with the most reviewed vessel centres")
    whole.legend(loc="lower left", fontsize=8, framealpha=0.95)
    fig.savefig(path, dpi=140)


def run(data: Path, out: Path) -> dict:
    cfg = Settings()
    scene = next((s for s in xview_scenes(data).values() if s.alias == LAGOS), None)
    if scene is None:
        raise ValueError("Lagos is missing from the xView3 inventory")
    with TrainingSet(data, "xview3") as ds, ExitStack() as stack:
        examples = [e for e in ds.examples("train") if e.scene == scene.id]
        if not examples:
            raise ValueError("Lagos requires pinned, reviewed training labels")
        ds.verify_xview_bands(scene.alias)
        reader = XViewReader(data)
        vv = stack.enter_context(reader.asset(scene.id, "VV")).dataset
        vh = stack.enter_context(reader.asset(scene.id, "VH")).dataset
        if vv.transform != vh.transform or vv.crs != vh.crs or vv.shape != vh.shape:
            raise ValueError("VV and VH grids disagree")
        mask_file = Path(vv.name).with_name("owiMask.tif")
        if file_hash(mask_file) != MASK_SHA256:
            raise ValueError("Lagos ocean mask differs from the pilot input pin")
        source = stack.enter_context(rasterio.open(mask_file))
        mask = stack.enter_context(
            WarpedVRT(
                source,
                crs=vv.crs,
                transform=vv.transform,
                width=vv.width,
                height=vv.height,
                resampling=Resampling.nearest,
            )
        )
        points = []
        for e in examples:
            assert e.window and e.center_xy
            cx, cy = e.center_xy
            target = {True: "vessel", False: "non_vessel", None: "unknown"}[e.presence]
            points.append((e.id, e.window.row + cy, e.window.col + cx, target, e.annotation_source))
        labels = pd.DataFrame(
            points, columns=["review_id", "row", "col", "target", "annotation_source"]
        )
        peaks, area = _scan(vv, vh, mask, labels, cfg, 1024)
        cand = pd.DataFrame(peaks, columns=["row", "col", "power_ratio", "winning_band"])
        cand["candidate_id"] = [f"{LAGOS}-cfar-{i:06d}" for i in range(len(cand))]
        cand["winning_band"] = cand.winning_band.map({0: "VV", 1: "VH"})
        if len(cand):
            xs, ys = rasterio.transform.xy(vv.transform, cand.row, cand.col, offset="center")
            cand["lon"], cand["lat"] = transform(vv.crs, "EPSG:4326", xs, ys)
        else:
            cand["lon"], cand["lat"] = [], []
        cand["scene"] = scene.id
        cand["acquired_start_utc"] = scene.time.start.isoformat()
        cand["acquired_end_utc"] = scene.time.end.isoformat()
        associate(labels, cand, cfg.match_radius_m / 10)
        _overlay(out / "overlay.png", vv, cand, labels)
        cand.to_csv(out / "candidates.csv", index=False)
        labels.to_csv(out / "reviewed_labels.csv", index=False)
        found = int((cand.outcome == "matched_vessel").sum())
        scored = int((labels.scored & (labels.target == "vessel")).sum())
        summary = dict(
            version="lagos-cfar-v1",
            scene=scene.id,
            settings=asdict(cfg),
            manifest_sha256=ds.manifest_sha256,
            mask_sha256=MASK_SHA256,
            scored_pixels=area,
            scored_km2=area * 0.0001,
            candidates=len(cand),
            candidate_outcomes=dict(Counter(cand.outcome)),
            reviewed_outcomes=dict(Counter(labels.outcome)),
            reviewed_vessels=int((labels.target == "vessel").sum()),
            reviewed_vessel_domain=dict(Counter(labels.loc[labels.target == "vessel", "domain"])),
            scored_vessels=scored,
            reviewed_vessel_recall=found / scored if scored else None,
        )
        write_json(out / "summary.json", summary)
        return summary
