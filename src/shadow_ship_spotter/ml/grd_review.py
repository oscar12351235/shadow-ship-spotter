"""Candidate ranking on the application's own radar product, with many more reviewed acquisitions.

Planetary Computer serves the exact ESA GRD products that xView3 annotated. SARFish republished
the reviewed xView3 labels in that native grid (``GRD_validation.csv``). Together they give
training and evaluation data in the same radar geometry and calibration chain as the South China
Sea application, and they lift the acquisition count from one per partition to dozens.
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import rasterio
from rasterio.warp import transform

from ..data.catalog import COLLECTION, STAC, Scene, bounds
from ..data.contracts import Origin, SourceError, acquisition_group, sensing_interval
from ..data.download import file_hash
from ..data.http import get_json
from ..data.storage import write_json
from ..data.training import Manifest
from . import grd
from .candidates import Scan, scan_grid

PINS = "splits/candidate-grd-inputs.json"
GRD_LABELS = "raw/xview3/GRD_validation.csv"
LABELS = "raw/xview3/validation.csv"
MAPPING = "raw/xview3/ESA_xView3_sceneName_mapping.csv"
MANIFEST = "splits/training-v1.json"
REVIEWED = ("manual", "ais/manual")
SIZE = 6144
SCAN_VERSION = "grd-scan-v1"
# Labels of these test acquisitions already informed a reported evaluation (native North Sea,
# and the two June 2020 RTC windows). They are reported separately from untouched tests.
PREVIOUSLY_EVALUATED = {"fc2f57371370c521v", "9b89b9dcce7dc85ev", "13dd786ee6c95e06v"}
NATIVE = {"b1844cde847a3942v", "fe6a8d80fb5ebb8ev", "fc2f57371370c521v"}


def _tables(data: Path) -> tuple[Manifest, pd.DataFrame, pd.Series, pd.Series]:
    manifest = Manifest.model_validate_json((data / MANIFEST).read_bytes())
    if file_hash(data / LABELS) != manifest.sha256[LABELS]:
        raise ValueError("reviewed labels differ from the training manifest")
    grd_labels = pd.read_csv(data / GRD_LABELS, low_memory=False)
    shore = (
        pd.read_csv(data / LABELS, usecols=["detect_id", "distance_from_shore_km"])
        .set_index("detect_id")
        .distance_from_shore_km
    )
    parents = pd.read_csv(data / MAPPING).set_index("XVIEW3_SCENENAME").ESA_SCENENAME
    return manifest, grd_labels, shore, parents


def pin_inputs(data: Path, workers: int = 4) -> dict:
    """Choose, fetch and pin one window per reviewed acquisition. Requires network access."""
    manifest, labels, _, parents = _tables(data)
    reviewed = labels[labels.source.isin(REVIEWED)]
    pins: dict[str, Any] = dict(
        version=1,
        size=SIZE,
        step=256,
        selection=(
            "per acquisition, the lattice window holding the most reviewed vessel centres "
            "in GRD_validation.csv; ties to the smallest row, then column"
        ),
        sha256={p: file_hash(data / p) for p in (GRD_LABELS, LABELS, MAPPING, MANIFEST)},
        unavailable={},
        windows={},
        tiles={},
    )
    plans = {}
    for alias, rows in sorted(reviewed.groupby("scene_id")):
        parent = parents[alias]
        if set(rows.GRD_product_identifier) != {parent}:
            raise ValueError(f"GRD labels for {alias} name a different product")
        try:
            item = get_json(f"{STAC}/collections/{COLLECTION}/items/{parent.rsplit('_', 1)[0]}")
        except SourceError as exc:
            if not str(exc).endswith(("HTTP 404", "HTTP 410")):
                raise  # a network failure must never exclude an acquisition
            pins["unavailable"][alias] = dict(parent=parent, reason=f"catalogue: {exc.state}")
            continue
        width, height = item["properties"]["s1:shape"]
        vessels = rows[rows.is_vessel.eq(True)]
        col, row = grd.choose_window(
            native_row(vessels.detect_scene_row, height),
            vessels.detect_scene_column.to_numpy(int),
            width,
            height,
            SIZE,
        )
        plans[alias] = (parent, [col, row, SIZE, SIZE])

    def get(alias):
        parent, window = plans[alias]
        return alias, grd.fetch(data, alias, parent, window)

    with ThreadPoolExecutor(workers) as pool:
        roots = dict(pool.map(get, sorted(plans)))
    path = grd.geoid_grid(data, None, online=True)
    pins["geoid"] = dict(url=grd.GEOID_URL, size=path.stat().st_size, sha256=file_hash(path))
    geoid = grd.Geoid(path)
    names: set[str] = set()
    for alias, (parent, window) in sorted(plans.items()):
        rec = json.loads((roots[alias] / "receipt.json").read_text())
        geo = grd.Geolocation(rec["gcps"], geoid=geoid)
        col, row, w, h = window
        edge = np.r_[0:w:256, w - 1]
        rr = np.concatenate([np.full(edge.size, 0), np.full(edge.size, h - 1), edge, edge])
        cc = np.concatenate([edge, edge, np.full(edge.size, 0), np.full(edge.size, w - 1)])
        lon, lat = geo(rr + row, cc + col)
        tiles = grd.tiles_for(lon, lat)
        names.update(tiles)
        pins["windows"][alias] = dict(
            parent=parent,
            role=manifest.split(parent),
            window=window,
            files={k: v["sha256"] for k, v in rec["files"].items()},
            tiles=tiles,
        )
    for tile in sorted(names):
        listing = grd.worldcover_listing(tile)
        if listing is not None:
            path = grd.worldcover_tile(data, listing, online=True)
            listing["sha256"] = file_hash(path)
        pins["tiles"][tile] = listing
    write_json(data / PINS, pins)
    return pins


def native_row(grd_row, height: int) -> np.ndarray:
    """SARFish counts GRD rows from the last line of the measurement raster.

    Planetary Computer keeps the SAFE line order; its 231 control points equal the product
    annotation's geolocation grid. Geolocating ``height - 1 - row`` placed the reviewed labels
    of all 45 available acquisitions within a median 16-75 m of their published WGS84
    positions, against 28-175 km without the flip. The image-response check confirms it.
    """
    return height - 1 - np.asarray(grd_row, dtype=int)


def window_labels(table, shore, alias, window, height: int) -> pd.DataFrame:
    """Reviewed native-grid annotations inside the window, in window coordinates."""
    col0, row0, w, h = window
    d = table[(table.scene_id == alias) & table.source.isin(REVIEWED)]
    rows = native_row(d.detect_scene_row, height) - row0
    cols = d.detect_scene_column.to_numpy(int) - col0
    keep = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
    d = d[keep]
    distance = shore.reindex(d.detect_id).to_numpy()
    return pd.DataFrame(
        dict(
            review_id=d.detect_id.to_numpy(),
            row=rows[keep],
            col=cols[keep],
            target=d.is_vessel.map({True: "vessel", False: "non_vessel"})
            .fillna("unknown")
            .to_numpy(),
            annotation_source=d.source.to_numpy(),
            shore_km=np.where((distance >= 0) & (distance < 9999), distance, np.nan),
            lon=d.detect_lon.to_numpy(),
            lat=d.detect_lat.to_numpy(),
            domain="outside_water_search",
            owi=-32768,
            worldcover=0,
        )
    )


class GrdWindow:
    """One acquisition window, calibrated on demand. Experiment windows are pinned; inference
    windows (``spec["files"]`` absent) are verified against their own receipt."""

    def __init__(self, data: Path, pins: dict, alias: str, online: bool, root: str = grd.ROOT):
        self.data, self.pins, self.alias = data, pins, alias
        self.spec = pins["windows"][alias]
        self.parent = self.spec["parent"]
        self.col0, self.row0, self.width, self.height = self.spec["window"]
        if not (data / root / alias).exists() and not online:
            raise ValueError(f"missing GRD window for {alias}; use --online to fetch")
        self.root = grd.fetch(
            data, alias, self.parent, self.spec["window"], self.spec.get("files"), root
        )
        self.receipt = json.loads((self.root / "receipt.json").read_text())
        self.geoid = grd.Geoid(grd.geoid_grid(data, pins.get("geoid"), online))
        self.geo = grd.Geolocation(self.receipt["gcps"], geoid=self.geoid)
        self.online = online

    def lonlat(self, rows, cols):
        return self.geo(np.asarray(rows) + self.row0, np.asarray(cols) + self.col0)

    def sigma0(self, remove_noise: bool = False) -> tuple[np.ndarray, np.ndarray]:
        bands = []
        for b in grd.BANDS:
            with rasterio.open(self.root / f"{b}.tif") as src:
                dn = src.read(1)
            bands.append(
                grd.sigma0_db(
                    dn,
                    (self.root / f"calibration-{b}.xml").read_bytes(),
                    self.row0,
                    self.col0,
                    (self.root / f"noise-{b}.xml").read_bytes() if remove_noise else None,
                )
            )
        return bands[0], bands[1]

    def noise_equivalent(self, band: str) -> np.ndarray:
        return grd.noise_equivalent_db(
            (self.root / f"noise-{band}.xml").read_bytes(),
            (self.root / f"calibration-{band}.xml").read_bytes(),
            self.row0,
            self.col0,
            (self.height, self.width),
        )

    def water(self) -> tuple[np.ndarray, np.ndarray]:
        tiles = {
            t: (
                grd.worldcover_tile(self.data, pin, self.online)
                if (pin := self.pins["tiles"][t])
                else None
            )
            for t in self.spec["tiles"]
        }
        return grd.water_layers(self.geo, self.spec["window"], tiles)

    def scene(self) -> Scene:
        rr = np.array([0, 0, self.height - 1, self.height - 1])
        cc = np.array([0, self.width - 1, 0, self.width - 1])
        lon, lat = self.lonlat(rr, cc)
        return Scene(
            id=self.parent,
            alias=self.alias,
            time=sensing_interval(self.parent),
            bounds=bounds((lon.min(), lat.min(), lon.max(), lat.max())),
            extent_kind="raster_envelope",
            bands=("VV", "VH"),
            crs=None,
            width=self.width,
            height=self.height,
            origin=Origin(
                source=COLLECTION,
                asset=f"{self.parent}/measurement",
                product=grd.PRODUCT,
                revision=self.receipt["files"]["vv.tif"]["sha256"],
                transformations=(
                    "native-grid window",
                    "thermal-noise-corrected sigma0 dB from product annotation",
                ),
            ),
        )


def _scan_one(args) -> str:
    data, pins, alias, online, cache = args
    _, table, shore, _ = _tables(data)
    w = GrdWindow(data, pins, alias, online)
    vv, vh = w.sigma0()
    cover, fallback = w.water()
    labels = window_labels(table, shore, alias, w.spec["window"], w.receipt["shape"][1])
    s = scan_grid(
        w.scene(),
        labels.drop(columns=["lon", "lat"]),
        grd.ArrayBand(vv),
        grd.ArrayBand(vh),
        grd.ArrayBand(fallback),
        [grd.ArrayBand(cover)],
        False,
        lonlat=w.lonlat,
    )
    dest = cache / alias
    dest.mkdir(parents=True, exist_ok=True)
    s.candidates.to_parquet(dest / "candidates.parquet", index=False)
    s.labels.to_parquet(dest / "labels.parquet", index=False)
    write_json(
        dest / "scan.json",
        dict(
            version=SCAN_VERSION,
            files=w.spec["files"],
            area_km2=s.area,
            scene=json.loads(s.scene.model_dump_json()),
            mapped_water_fraction=float((cover == 80).mean()),
            no_land_tile_fraction=float((fallback == 0).mean()),
        ),
    )
    return alias


def scans(data: Path, pins: dict, aliases, online: bool, cache: Path, workers: int = 4):
    """Scan every window once and reuse verified results keyed by the pinned input digests."""

    def fresh(alias):
        meta = cache / alias / "scan.json"
        if not meta.is_file():
            return False
        m = json.loads(meta.read_text())
        return m["version"] == SCAN_VERSION and m["files"] == pins["windows"][alias]["files"]

    todo = [a for a in aliases if not fresh(a)]
    if todo:
        with ProcessPoolExecutor(workers) as pool:
            for _ in pool.map(_scan_one, [(data, pins, a, online, cache) for a in todo]):
                pass
    out = {}
    for alias in aliases:
        meta = json.loads((cache / alias / "scan.json").read_text())
        out[alias] = Scan(
            Scene.model_validate(meta["scene"]),
            pd.read_parquet(cache / alias / "candidates.parquet"),
            pd.read_parquet(cache / alias / "labels.parquet"),
            meta["area_km2"],
        )
    return out


def label_response(bands, rows, cols, half: int = 20) -> dict:
    """Cut label-centred patches from full-window bands and measure them."""
    h, w = bands[0].shape
    keep = (rows >= half) & (rows < h - half) & (cols >= half) & (cols < w - half)
    rr, cc = np.mgrid[-half : half + 1, -half : half + 1]
    rows, cols = rows[keep], cols[keep]
    arr = np.stack(
        [band[rows[:, None, None] + rr, cols[:, None, None] + cc] for band in bands], axis=1
    )
    return response(arr)


def response(arr: np.ndarray, radius: int = 5) -> dict:
    """How tightly reviewed centres sit on radar returns, from patches shaped (n, 2, 41, 41).

    The mean label-centred excess image (each patch minus its median) locates any systematic
    offset. Per label, we also find the brightest pixel of either band within ``radius`` pixels
    of the centre and report its offset. A uniform draw from that disk would fall within one
    pixel of the centre with probability 9/81.
    """
    result: dict[str, Any] = dict(labels=len(arr))
    if not len(arr):
        return result
    half = arr.shape[-1] // 2
    rr, cc = np.mgrid[-half : half + 1, -half : half + 1]
    excess = arr - np.nanmedian(arr, axis=(2, 3), keepdims=True)
    for b, name in enumerate(("vv", "vh")):
        mean = np.nanmean(excess[:, b], axis=0)
        iy, ix = np.unravel_index(np.nanargmax(mean), mean.shape)
        result[name] = dict(
            mean_excess_db_at_label=float(mean[half, half]),
            peak_offset_px=[int(iy - half), int(ix - half)],
            mean_excess_db_at_peak=float(mean[iy, ix]),
        )
    both = np.fmax(excess[:, 0], excess[:, 1])
    disk = (rr**2 + cc**2) <= radius**2
    flat = np.where(disk & np.isfinite(both), both, -np.inf).reshape(len(arr), -1)
    best = np.argmax(flat, axis=1)
    dy, dx = rr.ravel()[best], cc.ravel()[best]
    dist = np.hypot(dy, dx)
    result["brightest_within_50m"] = dict(
        median_offset_px=[float(np.median(dy)), float(np.median(dx))],
        median_distance_m=float(np.median(dist) * 10),
        within_10m=float((dist <= 1).mean()),
        within_20m=float((dist <= 2).mean()),
        chance_within_10m=float(9 / disk.sum()),
    )
    return result


def alignment(data: Path, pins: dict, aliases, online: bool) -> tuple[dict, dict]:
    """Step 2. Do the native-grid labels land on radar returns in the Planetary Computer GRD?"""
    _, table, shore, _ = _tables(data)
    per_window = {}
    pooled: dict[str, list] = {"corrected": [], "published": []}
    for alias in aliases:
        w = GrdWindow(data, pins, alias, online)
        vv, vh = w.sigma0()
        labels = window_labels(table, shore, alias, w.spec["window"], w.receipt["shape"][1])
        vessel = labels[labels.target == "vessel"]
        lon, lat = w.lonlat(vessel.row.to_numpy(), vessel.col.to_numpy())
        error = grd.metres_between(lon, lat, vessel.lon.to_numpy(), vessel.lat.to_numpy())
        # The same labels from the control points as published, and without the row flip.
        rows, cols = vessel.row.to_numpy() + w.row0, vessel.col.to_numpy() + w.col0
        plain = grd.Geolocation(w.receipt["gcps"], sea_level=False)
        published = grd.metres_between(*plain(rows, cols), vessel.lon, vessel.lat)
        height = w.receipt["shape"][1]
        lon0, lat0 = plain(height - 1 - rows, cols)
        unflipped = grd.metres_between(lon0, lat0, vessel.lon.to_numpy(), vessel.lat.to_numpy())
        pooled["corrected"].append(error)
        pooled["published"].append(np.asarray(published))
        centre = w.lonlat(np.array([w.height // 2]), np.array([w.width // 2]))
        rng = np.random.default_rng(7)
        finite = np.isfinite(vv) & np.isfinite(vh)
        ys, xs = np.nonzero(finite[25:-25:7, 25:-25:7])
        pick = rng.choice(len(ys), size=min(500, len(ys)), replace=False)
        per_window[alias] = dict(
            role=w.spec["role"],
            centre_lonlat=[float(centre[0][0]), float(centre[1][0])],
            vessels=label_response((vv, vh), vessel.row.to_numpy(), vessel.col.to_numpy()),
            random_valid_pixels=label_response((vv, vh), ys[pick] * 7 + 25, xs[pick] * 7 + 25),
            geolocation_vs_label_wgs84_m=(
                dict(
                    median=float(np.median(error)),
                    p90=float(np.percentile(error, 90)),
                    max=float(error.max()),
                )
                if len(error)
                else None
            ),
            geolocation_published_control_points_m=(
                dict(
                    median=float(np.median(published)),
                    p90=float(np.percentile(published, 90)),
                    max=float(published.max()),
                )
                if len(published)
                else None
            ),
            geolocation_without_row_flip_median_m=(
                float(np.median(unflipped)) if len(unflipped) else None
            ),
        )

    def stats(errors):
        e = np.concatenate(errors)
        return dict(
            labels=len(e),
            median=float(np.median(e)),
            p90=float(np.percentile(e, 90)),
            over_100m=int((e > 100).sum()),
            over_200m=int((e > 200).sum()),
            over_500m=int((e > 500).sum()),
        )

    return per_window, {k: stats(v) for k, v in pooled.items()}


def native_label_response(data: Path, alias: str) -> dict:
    """The same measurement on xView3's processed raster of the same overpass, for reference."""
    from ..data.training import TrainingSet

    raw = data / "raw/xview3/scenes" / alias / alias
    table = pd.read_csv(data / LABELS, low_memory=False)
    d = table[(table.scene_id == alias) & table.source.isin(REVIEWED) & table.is_vessel.eq(True)]
    with TrainingSet(data, "xview3") as ds:
        ds.verify_xview_bands(alias)
    patches = []
    with ExitStack() as stack:
        srcs = [stack.enter_context(rasterio.open(raw / f"{p}_dB.tif")) for p in ("VV", "VH")]
        for r, c in zip(d.detect_scene_row, d.detect_scene_column, strict=True):
            win = rasterio.windows.Window(c - 20, r - 20, 41, 41)
            patches.append(
                [
                    s.read(1, window=win, boundless=True, masked=True, out_dtype="float32").filled(
                        np.nan
                    )
                    for s in srcs
                ]
            )
    return response(np.asarray(patches))


def radiometric_bridge(data: Path, pins: dict, alias: str, online: bool, step: int = 512) -> dict:
    """Calibrated GRD against xView3's raster of the same overpass, at the same WGS84 points.

    Water patches (80 x 80, entirely WorldCover permanent water) compare mean linear power,
    with and without thermal-noise subtraction, next to the annotated noise-equivalent level.
    Reviewed vessels compare the brightest pixel within 3 pixels of each centre.
    """
    _, table, shore, _ = _tables(data)
    w = GrdWindow(data, pins, alias, online)
    kept = w.sigma0()
    removed = w.sigma0(remove_noise=True)
    cover, _ = w.water()
    labels = window_labels(table, shore, alias, w.spec["window"], w.receipt["shape"][1])
    native = pd.read_csv(data / LABELS, low_memory=False).set_index("detect_id")
    raw = data / "raw/xview3/scenes" / alias / alias

    def db(x):
        return float(10 * np.log10(max(float(np.mean(x)), 1e-6)))

    out: dict[str, Any] = dict(scene=w.parent)
    for i, name in enumerate(("vv", "vh")):
        nesz = w.noise_equivalent(name)
        rows = []
        with rasterio.open(raw / f"{name.upper()}_dB.tif") as src:
            for r in range(256, w.height - 40, step):
                for c in range(256, w.width - 40, step):
                    patch = np.s_[r - 40 : r + 40, c - 40 : c + 40]
                    if (cover[patch] != 80).any() or not np.isfinite(kept[i][patch]).all():
                        continue
                    lon, lat = w.lonlat(np.array([r]), np.array([c]))
                    xs, ys = transform("EPSG:4326", src.crs, lon, lat)
                    nr, nc = src.index(xs[0], ys[0])
                    b = src.read(
                        1,
                        window=rasterio.windows.Window(nc - 40, nr - 40, 80, 80),
                        boundless=True,
                        masked=True,
                        out_dtype="float32",
                    )
                    if np.ma.getmaskarray(b).any():
                        continue
                    rows.append(
                        (
                            db(10 ** (kept[i][patch] / 10)),
                            db(10 ** (removed[i][patch] / 10)),
                            db(10 ** (b.data / 10)),
                            db(10 ** (nesz[patch] / 10)),
                            float((b.data < -35).mean()),
                        )
                    )
            v = labels[labels.target == "vessel"]
            v = v[(v.row >= 3) & (v.row < w.height - 3) & (v.col >= 3) & (v.col < w.width - 3)]
            peaks = []
            for rid, r, c in zip(v.review_id, v.row, v.col, strict=True):
                n = native.loc[rid]
                win = rasterio.windows.Window(
                    n.detect_scene_column - 3, n.detect_scene_row - 3, 7, 7
                )
                b = src.read(1, window=win, boundless=True, masked=True, out_dtype="float32")
                if np.ma.getmaskarray(b).all():
                    continue
                peaks.append(float(np.nanmax(kept[i][r - 3 : r + 4, c - 3 : c + 4]) - b.max()))
        a = np.asarray(rows)
        out[name] = dict(
            water_patches=len(a),
            water_db_median=dict(
                grd_noise_kept=float(np.median(a[:, 0])),
                grd_noise_removed=float(np.median(a[:, 1])),
                xview3=float(np.median(a[:, 2])),
                noise_equivalent=float(np.median(a[:, 3])),
            ),
            water_grd_minus_xview3_db=float(np.median(a[:, 0] - a[:, 2])),
            water_grd_noise_removed_minus_xview3_db=float(np.median(a[:, 1] - a[:, 2])),
            xview3_fraction_below_minus35db=float(np.median(a[:, 4])),
            vessels=len(peaks),
            vessel_peak_grd_minus_xview3_db=float(np.median(peaks)) if peaks else None,
        )
    return out


def acquisitions(pins: dict) -> dict[str, list[str]]:
    roles: dict[str, list[str]] = {"train": [], "validation": [], "test": [], "evaluated": []}
    for alias, spec in sorted(pins["windows"].items()):
        role = spec["role"]
        if role == "test" and alias in PREVIOUSLY_EVALUATED:
            role = "evaluated"
        roles[role].append(alias)
    groups = [acquisition_group(pins["windows"][a]["parent"]) for a in pins["windows"]]
    if len(set(groups)) != len(groups):
        # Adjacent slices of one datatake share a partition by construction; keep that visible.
        roles["shared_datatake_groups"] = sorted({g for g in groups if groups.count(g) > 1})
    return roles


def workers() -> int:
    return max(1, min(6, (os.cpu_count() or 2) // 2))


# ---------------------------------------------------------------------------------------------
# Step 3: more acquisitions, frozen on validation, compared on untouched test acquisitions.
# ---------------------------------------------------------------------------------------------

V2_FROZEN = "processed/ml-pilot/v2/candidates/frozen.json"
# Absolute-dB ranking features: the value at the peak and the local (mostly water) median.
DB_FEATURES = {
    "vv_db": ("vv", "vessel_peak_grd_minus_xview3_db"),
    "vh_db": ("vh", "vessel_peak_grd_minus_xview3_db"),
    "local_vv_db": ("vv", "water_grd_minus_xview3_db"),
    "local_vh_db": ("vh", "water_grd_minus_xview3_db"),
}
CAPACITY = [  # (trees, depth, learning rate); the first is the frozen v2 recipe
    (64, 3, 0.08),
    (200, 3, 0.08),
    (200, 5, 0.05),
    (400, 5, 0.05),
]
CURVE_SIZES = (1, 2, 4, 8, 16)
CURVE_SEEDS = 3


class Pool:
    """Exact ``candidates.evaluate`` counts summed over acquisitions, without DataFrame writes.

    Association follows ``cfar.associate``: reviewed vessels first, then reviewed non-vessels
    among the remaining peaks, each a maximum-cardinality, minimum-distance matching within
    200 m. Only peaks within that radius of some reviewed centre can match, so matching runs on
    those alone. Every other retained peak above the cutoff is an unresolved additional alert.
    """

    def __init__(self, scans: list[Scan]):
        from scipy.spatial import cKDTree

        self.scans = scans
        self.parts = []
        for s in scans:
            labels, c = s.labels, s.candidates
            xy = labels[["row", "col"]].to_numpy(float)
            near = np.zeros(len(c), dtype=bool)
            if len(labels) and len(c):
                hits = cKDTree(xy).query_ball_point(
                    c[["row", "col"]].to_numpy(), 20.0, return_length=True
                )
                near = np.asarray(hits) > 0
            scored = labels.scored.to_numpy(bool)
            vessel = labels.target.eq("vessel").to_numpy()
            self.parts.append(
                dict(
                    scan=s,
                    near=np.flatnonzero(near),
                    near_xy=c.loc[near, ["row", "col"]].to_numpy(float),
                    vessel_xy=xy[scored & vessel],
                    vessel_shore=labels.shore_km.to_numpy(float)[scored & vessel],
                    other_xy=xy[scored & labels.target.eq("non_vessel").to_numpy()],
                    reviewed_vessels=int(vessel.sum()),
                    nearshore_vessels=int((vessel & (labels.shore_km <= 2).to_numpy()).sum()),
                    area_km2=float(s.area),
                )
            )

    def per_scan(self, threshold: float, field: str) -> list[dict]:
        from .cfar import assign

        out = []
        for p in self.parts:
            values = p["scan"].candidates[field].to_numpy()
            keep = values[p["near"]] >= threshold
            xy = p["near_xy"][keep]
            matches = assign(p["vessel_xy"], xy, 20.0)
            taken = np.zeros(len(xy), dtype=bool)
            taken[[j for _, j, _ in matches]] = True
            others = assign(p["other_xy"], xy[~taken], 20.0)
            shore = p["vessel_shore"][[i for i, _, _ in matches]]
            out.append(
                dict(
                    reviewed_vessels=p["reviewed_vessels"],
                    found=len(matches),
                    nearshore_vessels=p["nearshore_vessels"],
                    nearshore_found=int((shore <= 2).sum()),
                    assigned_within_50m=sum(1 for *_, d in matches if d * 10 <= 50),
                    candidates=int((values >= threshold).sum()),
                    known_false=len(others),
                    area_km2=p["area_km2"],
                )
            )
        return out

    @staticmethod
    def combine(parts: list[dict], threshold: float | None = None) -> dict:
        t = {k: sum(p[k] for p in parts) for k in parts[0]}
        additional = t["candidates"] - t["found"]
        t.update(
            threshold=threshold,
            recall_all=t["found"] / t["reviewed_vessels"] if t["reviewed_vessels"] else None,
            recall_within_50m=(
                t["assigned_within_50m"] / t["reviewed_vessels"] if t["reviewed_vessels"] else None
            ),
            nearshore_recall=(
                t["nearshore_found"] / t["nearshore_vessels"] if t["nearshore_vessels"] else None
            ),
            unresolved=additional - t["known_false"],
            additional_reviews_per_100km2=100 * additional / t["area_km2"],
            known_false_per_100km2=100 * t["known_false"] / t["area_km2"],
        )
        return t

    def metrics(self, threshold: float, field: str) -> dict:
        return self.combine(self.per_scan(threshold, field), threshold)

    def points(self, field: str, recall_target=0.90, budget=5.0) -> dict:
        """Pooled versions of ``candidates.operating_points``: both queue cutoffs on one field."""
        values = np.unique(np.concatenate([s.candidates[field].to_numpy() for s in self.scans]))
        values = values[::-1]
        values = np.r_[np.nextafter(values[0], np.inf), values]
        memo: dict[int, dict] = {}

        def at(i):
            if i not in memo:
                memo[i] = self.metrics(float(values[i]), field)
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

        hit = first(lambda m: m["recall_all"] >= recall_target)
        if at(hit)["recall_all"] < recall_target:
            hit = first(lambda m: m["found"] >= at(hit)["found"])
        over = first(lambda m: m["additional_reviews_per_100km2"] > budget)
        limited = over - 1 if at(over)["additional_reviews_per_100km2"] > budget else over
        return dict(field=field, recall=at(hit), budget=at(max(0, limited)))


def selection_key(trial: dict, target=0.90):
    m = trial["recall"]
    return (max(0, target - m["recall_all"]), m["additional_reviews_per_100km2"])


def freeze(trials: list[dict]) -> dict:
    """Same rule as the v2 policy: each queue takes the field that serves it best."""
    high = min(trials, key=selection_key)
    limited = max(
        trials, key=lambda t: (t["budget"]["found"], -t["budget"]["additional_reviews_per_100km2"])
    )
    return dict(
        recall_field=high["field"],
        recall_cut=high["recall"]["threshold"],
        budget_field=limited["field"],
        budget_cut=limited["budget"]["threshold"],
    )


def with_scores(scans: list[Scan], model: dict | None, offsets=None) -> list[Scan]:
    """Copies of the scans carrying ``review_score`` from a portable tree model."""
    from .candidate_priority import scores

    out = []
    for s in scans:
        c = s.candidates.copy()
        if model is not None:
            x = c
            if offsets:
                x = c.copy()
                for col, offset in offsets.items():
                    x[col] = x[col] - offset
            c["review_score"] = scores(x, model) if len(c) else []
        out.append(Scan(s.scene, c, s.labels, s.area))
    return out


def learning_curve(train: list[Scan], validation: list[Scan], rng_seed: int = 4104) -> dict:
    """Validation-pool operating points as training acquisitions are added (v2 recipe)."""
    from .candidate_priority import fit
    from .candidates import FEATURES

    pool_rows = []
    rng = np.random.default_rng(rng_seed)
    sizes = [k for k in CURVE_SIZES if k < len(train)] + [len(train)]
    for k in sizes:
        for seed in range(CURVE_SEEDS if k < len(train) else 1):
            pick = sorted(rng.choice(len(train), size=k, replace=False))
            model, _ = fit([train[i] for i in pick], FEATURES)
            pts = Pool(with_scores(validation, model)).points("review_score")
            pool_rows.append(
                dict(
                    acquisitions=k,
                    draw=seed,
                    training=[train[i].scene.alias for i in pick],
                    reviewed_vessel_peaks=int(model["counts"].get("matched_vessel", 0)),
                    recall_queue_additional_per_100km2=pts["recall"][
                        "additional_reviews_per_100km2"
                    ],
                    recall_queue_recall=pts["recall"]["recall_all"],
                    budget_queue_recall=pts["budget"]["recall_all"],
                    budget_queue_additional_per_100km2=pts["budget"][
                        "additional_reviews_per_100km2"
                    ],
                )
            )
    contrast = Pool(validation).points("score")
    return dict(
        note=(
            "Oracle cutoffs on the pooled validation acquisitions. These compare rankings, "
            "not deployable queues; frozen cutoffs are evaluated on test acquisitions."
        ),
        contrast_only=dict(
            recall_queue_additional_per_100km2=contrast["recall"]["additional_reviews_per_100km2"],
            recall_queue_recall=contrast["recall"]["recall_all"],
            budget_queue_recall=contrast["budget"]["recall_all"],
        ),
        draws=pool_rows,
    )


def report(pool: Pool, frozen: dict) -> dict:
    """Frozen high-recall and review-budget queues, pooled and per acquisition."""
    rows: dict[str, dict] = {}
    out: dict[str, Any] = {}
    for queue in ("recall", "budget"):
        parts = pool.per_scan(frozen[f"{queue}_cut"], frozen[f"{queue}_field"])
        pooled = Pool.combine(parts, frozen[f"{queue}_cut"])
        pooled["recall_target_met"] = bool(pooled["recall_all"] >= 0.90)
        pooled["review_budget_met"] = bool(pooled["additional_reviews_per_100km2"] <= 5.0)
        out[queue] = pooled
        for s, p in zip(pool.scans, parts, strict=True):
            rows.setdefault(s.scene.alias, {})[queue] = Pool.combine([p])
    # Ranking quality alone: the cutoff that would have met the alert budget on this pool.
    field = frozen["budget_field"]
    out["oracle_at_budget"] = pool.points(field)["budget"]
    out["per_acquisition"] = rows
    return out


def load_pins(data: Path) -> dict:
    pins = json.loads((data / PINS).read_text())
    for path, digest in pins["sha256"].items():
        if file_hash(data / path) != digest:
            raise ValueError(f"{path} differs from the pinned GRD experiment inputs")
    return pins


def run_alignment(data: Path, out: Path, online: bool = False) -> dict:
    """Step 2. Label alignment on every window, and same-overpass radiometry where xView3's own
    raster is local. These checks use labels and pixels only; no model is involved."""
    pins = load_pins(data)
    roles = acquisitions(pins)
    every = roles["train"] + roles["validation"] + roles["test"] + roles["evaluated"]
    out.mkdir(parents=True, exist_ok=True)
    windows, pooled = alignment(data, pins, every, online)
    checks = dict(
        windows=windows,
        pooled_geolocation_vs_label_wgs84_m=pooled,
        xview3_reference={a: native_label_response(data, a) for a in sorted(NATIVE)},
        radiometry={a: radiometric_bridge(data, pins, a, online) for a in sorted(NATIVE)},
    )
    write_json(out / "alignment.json", checks)
    alignment_figure(checks, out / "alignment.png")
    return checks


def alignment_headline(checks: dict) -> dict:
    """Pooled step 2 figures for the command line."""
    w = checks["windows"].values()
    med = [v["geolocation_vs_label_wgs84_m"]["median"] for v in w]
    raw = [v["geolocation_published_control_points_m"]["median"] for v in w]
    hit = [v["vessels"]["brightest_within_50m"]["within_20m"] for v in w]
    chance = [v["random_valid_pixels"]["brightest_within_50m"]["within_20m"] for v in w]
    return dict(
        windows=len(med),
        reviewed_vessels=sum(v["vessels"]["labels"] for v in w),
        pooled_geolocation_m=checks["pooled_geolocation_vs_label_wgs84_m"],
        window_median_geolocation_m=dict(
            corrected=[float(min(med)), float(np.median(med)), float(max(med))],
            published_control_points=[float(min(raw)), float(np.median(raw)), float(max(raw))],
        ),
        brightest_within_20m_median=dict(
            vessels=float(np.median(hit)),
            random=float(np.median(chance)),
            xview3_rasters=[
                r["brightest_within_50m"]["within_20m"] for r in checks["xview3_reference"].values()
            ],
        ),
        radiometry={
            a: {
                b: {
                    k: v[b][k]
                    for k in (
                        "water_grd_minus_xview3_db",
                        "vessel_peak_grd_minus_xview3_db",
                        "water_grd_noise_removed_minus_xview3_db",
                    )
                }
                for b in ("vv", "vh")
            }
            for a, v in checks["radiometry"].items()
        },
    )


def run(data: Path, out: Path, online: bool = False) -> dict:
    """Step 2 checks and the step 3 comparison. Writes JSON summaries under ``out``."""
    from .candidate_priority import fit
    from .candidates import FEATURES, PROPOSAL_FLOOR

    pins_path = data / PINS
    pins = load_pins(data)
    roles = acquisitions(pins)
    every = roles["train"] + roles["validation"] + roles["test"] + roles["evaluated"]
    checks = run_alignment(data, out, online)

    cache = data / "processed/ml-pilot/v3/grd-scans"
    all_scans = scans(data, pins, every, online, cache, workers())
    train = [all_scans[a] for a in roles["train"]]
    val = [all_scans[a] for a in roles["validation"]]
    tests = {k: [all_scans[a] for a in roles[k]] for k in ("test", "evaluated")}

    curve = learning_curve(train, val)
    write_json(out / "learning_curve.json", curve)

    models: dict[str, dict] = {}
    provenance = dict(
        product=grd.PRODUCT,
        inputs_sha256=file_hash(pins_path),
        proposal_floor=PROPOSAL_FLOOR,
    )
    many = dict(
        trained_on=[s.scene.id for s in train], cutoffs_selected_on=[s.scene.id for s in val]
    )

    # A. No learning: radar contrast alone, cutoffs chosen on the validation pool.
    vpool = Pool(val)
    models["contrast"] = dict(
        **freeze([vpool.points("score")]),
        priority=None,
        trained_on=[],
        cutoffs_selected_on=many["cutoffs_selected_on"],
    )

    # B. The frozen native v2 ranker and cutoffs, applied unchanged after removing the
    # same-overpass offsets measured on its own training acquisition (Lagos): vessel peaks for
    # the peak-value features, water for the local medians. Contrast features are ratios.
    v2 = json.loads((data / V2_FROZEN).read_text())
    lagos = checks["radiometry"]["b1844cde847a3942v"]
    offsets = {col: lagos[band][key] for col, (band, key) in DB_FEATURES.items()}
    models["v2_frozen_native"] = dict(
        recall_field=v2["recall_field"],
        recall_cut=v2["recall_cut"],
        budget_field=v2["budget_field"],
        budget_cut=v2["budget_cut"],
        priority=v2["priority"],
        offsets_db=offsets,
        trained_on=v2["priority"]["training_scenes"],
        cutoffs_selected_on=[v2["development"][1]],
        source=dict(frozen_json=V2_FROZEN, sha256=file_hash(data / V2_FROZEN)),
    )

    # C. The v2 recipe and v2 data (Lagos train, Adriatic validation) refit on GRD.
    lagos_scan, adriatic = all_scans["b1844cde847a3942v"], all_scans["fe6a8d80fb5ebb8ev"]
    m, _ = fit([lagos_scan], FEATURES)
    one = Pool(with_scores([adriatic], m))
    models["v2_recipe_grd"] = dict(
        **freeze([Pool([adriatic]).points("score"), one.points("review_score")]),
        priority=m,
        trained_on=[lagos_scan.scene.id],
        cutoffs_selected_on=[adriatic.scene.id],
    )

    # D. The v2 recipe on every training acquisition; capacity chosen on the validation pool.
    trials = []
    for trees, depth, rate in CAPACITY:
        m, examples = fit(train, FEATURES, trees, depth, rate)
        pts = Pool(with_scores(val, m)).points("review_score")
        trials.append(((trees, depth, rate), m, examples, pts))
    best = min(trials, key=lambda t: selection_key(t[3]))
    (trees, depth, rate), m, examples, pts = best
    examples.to_csv(out / "priority_training_examples.csv", index=False)
    models["v3_many_acquisitions"] = dict(
        **freeze([vpool.points("score"), pts]),
        priority=m,
        **many,
        capacity=dict(trees=trees, depth=depth, learning_rate=rate),
        capacity_trials=[
            dict(
                trees=t[0][0],
                depth=t[0][1],
                learning_rate=t[0][2],
                recall_queue=t[3]["recall"],
                budget_queue=t[3]["budget"],
            )
            for t in trials
        ],
    )
    for name, spec in models.items():
        write_json(out / f"frozen-{name}.json", dict(**spec, **provenance, model=name))

    summary: dict[str, Any] = dict(roles=roles, unavailable=pins["unavailable"], models={})
    for name, spec in models.items():
        offsets_db = spec.get("offsets_db")
        summary["models"][name] = {
            split: report(Pool(with_scores(scans_, spec["priority"], offsets_db)), spec)
            for split, scans_ in (("validation", val), *tests.items())
        }
    ceiling = {
        split: Pool.combine(Pool(scans_).per_scan(PROPOSAL_FLOOR, "score"))
        for split, scans_ in (("validation", val), *tests.items())
    }
    summary["permissive_pool"] = ceiling

    def overlaps(a: Scene, b: Scene) -> bool:
        x, y = a.bounds, b.bounds
        return x.west < y.east and y.west < x.east and x.south < y.north and y.south < x.north

    # The pinned split separates acquisitions, not places. Record where tests revisit areas.
    summary["test_overlaps_training_area"] = {
        s.scene.alias: sorted(t.scene.alias for t in train if overlaps(s.scene, t.scene))
        for split in tests.values()
        for s in split
    }
    write_json(out / "summary.json", summary)
    ranking_figure(models, tests["test"], curve, out / "ranking.png")
    return summary


def headline(summary: dict) -> dict:
    """Pooled test results for each frozen model, for the command line."""
    keys = (
        "found",
        "reviewed_vessels",
        "recall_all",
        "recall_within_50m",
        "nearshore_recall",
        "additional_reviews_per_100km2",
        "known_false",
        "unresolved",
    )
    return {
        name: {
            split: {q: {k: r[q][k] for k in keys} for q in ("recall", "budget")}
            for split, r in splits.items()
        }
        for name, splits in summary["models"].items()
    }


def alignment_figure(checks: dict, path: Path) -> None:
    """Two panels: geolocation residual by latitude, and label response against chance."""
    from matplotlib.figure import Figure

    windows = checks["windows"]
    lat = np.array([abs(v["centre_lonlat"][1]) for v in windows.values()])
    resid = np.array([v["geolocation_vs_label_wgs84_m"]["median"] for v in windows.values()])
    raw = np.array(
        [v["geolocation_published_control_points_m"]["median"] for v in windows.values()]
    )
    hit = np.array([v["vessels"]["brightest_within_50m"]["within_20m"] for v in windows.values()])
    chance = np.array(
        [v["random_valid_pixels"]["brightest_within_50m"]["within_20m"] for v in windows.values()]
    )
    fig = Figure(figsize=(10, 4), layout="constrained")
    a, b = fig.subplots(1, 2)
    a.scatter(lat, raw, s=18, color="#bbbbbb", label="control points as published")
    a.scatter(lat, resid, s=18, color="#2a6f97", label="terrain and EGM96 geoid corrected")
    a.set_xlabel("|latitude| of window centre (deg)")
    a.set_ylabel("median distance to published label position (m)")
    a.set_title("Geolocation of GRD label pixels, per window")
    a.legend(loc="upper left", fontsize=8)
    a.set_ylim(0, None)
    order = np.argsort(hit)
    x = np.arange(len(hit))
    b.plot(x, hit[order], "o", ms=4, color="#2a6f97", label="reviewed vessel centres")
    b.plot(x, chance[order], "o", ms=4, color="#bbbbbb", label="random valid pixels")
    for ref in checks["xview3_reference"].values():
        b.axhline(ref["brightest_within_50m"]["within_20m"], color="#c1121f", lw=0.8, ls="--")
    b.set_xticks([])
    b.set_xlabel("acquisition windows, sorted")
    b.set_ylabel("brightest pixel within 20 m of the point")
    b.set_title("Label response (dashed: xView3's own rasters)")
    b.legend(loc="lower right", fontsize=8)
    b.set_ylim(0, 1)
    fig.savefig(path, dpi=150)


MODEL_STYLE = {  # fixed categorical order (validated palette slots 1-4), plus a line style
    "contrast": ("Radar contrast only", "#2a78d6", (0, (1, 2))),
    "v2_frozen_native": ("Frozen v2 (xView3 rasters)", "#eb6834", (0, (5, 2))),
    "v2_recipe_grd": ("v2 recipe on GRD, Lagos only", "#1baf7a", (0, (8, 2, 1, 2))),
    "v3_many_acquisitions": ("v3: 29 GRD acquisitions", "#eda100", "-"),
}


LABEL_AT = {
    "contrast": (40.0, (18, -22), "left"),
    "v2_frozen_native": (12.0, (14, -26), "left"),
    "v2_recipe_grd": (2.0, (30, -6), "left"),
    "v3_many_acquisitions": (3.0, (-70, 50), "left"),
}


def tradeoff(pool: Pool, field: str, points: int = 60) -> list[dict]:
    """Recall against additional alerts as the cutoff loosens, for one ranking field."""
    values = np.concatenate([s.candidates[field].to_numpy() for s in pool.scans])
    cuts = np.unique(np.quantile(values, 1 - np.geomspace(2e-4, 1, points)))[::-1]
    return [pool.metrics(float(t), field) for t in cuts]


def ranking_figure(models: dict, tests: list[Scan], curve: dict, path: Path) -> None:
    """Recall-workload curves on the untouched tests, and the validation learning curve."""
    from matplotlib.figure import Figure

    ink, muted = "#0b0b0b", "#52514e"
    fig = Figure(figsize=(11, 4.4), layout="constrained", facecolor="#fcfcfb")
    a, b = fig.subplots(1, 2, width_ratios=(1.35, 1))
    for ax in (a, b):
        ax.set_facecolor("#fcfcfb")
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color("#c9c8c2")
        ax.tick_params(colors=muted, labelsize=8)
        ax.grid(color="#e6e5e0", lw=0.6)
        ax.set_axisbelow(True)
    a.axhline(0.9, color=muted, lw=0.8, ls="--")
    a.axvline(5, color=muted, lw=0.8, ls="--")
    a.text(250, 0.875, "90% recall target", color=muted, fontsize=7.5)
    a.text(5.3, 0.03, "5 alerts / 100 km² budget", color=muted, fontsize=7.5)
    for name, spec in models.items():
        label, color, style = MODEL_STYLE[name]
        pool = Pool(with_scores(tests, spec["priority"], spec.get("offsets_db")))
        field = spec["recall_field"]
        pts = [m for m in tradeoff(pool, field) if m["additional_reviews_per_100km2"] > 0]
        x = [m["additional_reviews_per_100km2"] for m in pts]
        y = [m["recall_all"] for m in pts]
        a.plot(x, y, color=color, lw=2, ls=style, label=label)
        for queue, marker in (("recall", "o"), ("budget", "s")):
            m = pool.metrics(spec[f"{queue}_cut"], spec[f"{queue}_field"])
            a.plot(
                m["additional_reviews_per_100km2"],
                m["recall_all"],
                marker=marker,
                ms=8,
                color=color,
                mec="#fcfcfb",
                mew=2,
                ls="none",
            )
        # Direct label where this curve is apart from the others (x anchor, text offset).
        at, (dx, dy), ha = LABEL_AT[name]
        a.annotate(
            label,
            (at, float(np.interp(np.log(at), np.log(x), y))),
            xytext=(dx, dy),
            textcoords="offset points",
            fontsize=7.5,
            color=ink,
            ha=ha,
            va="center",
            arrowprops=dict(arrowstyle="-", color=muted, lw=0.6),
        )
    a.set_xscale("log")
    a.set_xlim(1, 2000)
    a.set_ylim(0, 1.02)
    a.set_xlabel("additional alerts per 100 km² of searched water", color=ink, fontsize=9)
    a.set_ylabel("share of reviewed vessels credited", color=ink, fontsize=9)
    a.set_title(
        "Untouched test acquisitions: recall against review workload\n"
        "(markers: frozen cutoffs; ● high-recall queue, ■ budget queue)",
        color=ink,
        fontsize=9.5,
        loc="left",
    )
    a.legend(loc="lower right", fontsize=7.5, frameon=False)

    draws = curve["draws"]
    k = np.array([d["acquisitions"] for d in draws])
    v = np.array([d["recall_queue_additional_per_100km2"] for d in draws])
    sizes = np.unique(k)
    b.scatter(k, v, s=36, color="#86b6ef", edgecolor="#fcfcfb", lw=1.5, zorder=3)
    b.plot(sizes, [v[k == n].mean() for n in sizes], color="#2a78d6", lw=2, zorder=2)
    base = curve["contrast_only"]["recall_queue_additional_per_100km2"]
    b.axhline(base, color=muted, lw=0.8, ls="--")
    b.text(1.05, base * 1.04, f"radar contrast only ({base:.0f})", color=muted, fontsize=7.5)
    b.set_xscale("log", base=2)
    b.set_xticks(sizes, [str(n) for n in sizes])
    b.set_ylim(0, base * 1.15)
    b.set_xlabel("training acquisitions (v2 recipe)", color=ink, fontsize=9)
    b.set_ylabel("additional alerts per 100 km² at 90% recall", color=ink, fontsize=9)
    b.set_title(
        "Validation pool: workload for 90% recall\n(dots: random draws; line: mean)",
        color=ink,
        fontsize=9.5,
        loc="left",
    )
    fig.savefig(path, dpi=150, facecolor=fig.get_facecolor())


def figures(data: Path, out: Path) -> None:
    """Rebuild ``ranking.png`` from a finished run's frozen models and the cached scans."""
    pins = load_pins(data)
    roles = acquisitions(pins)
    cache = data / "processed/ml-pilot/v3/grd-scans"
    tests = list(scans(data, pins, roles["test"], False, cache).values())
    models = {name: json.loads((out / f"frozen-{name}.json").read_text()) for name in MODEL_STYLE}
    curve = json.loads((out / "learning_curve.json").read_text())
    ranking_figure(models, tests, curve, out / "ranking.png")
