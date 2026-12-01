"""Pinned radar windows for a separate, date-disjoint Sentinel-1 RTC experiment."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
import rasterio
from rasterio.warp import transform
from rasterio.windows import Window

from ..data.download import file_hash
from ..data.http import get_json
from ..data.storage import publish_directory, write_json

SITES = {
    # Alias, WGS84 longitude / latitude, reviewed role. Same fixed window per region.
    "b1844cde847a3942v": (3.43, 6.42, "bridge"),
    "4da9db72dea50504v": (3.43, 6.42, "train"),
    "0d8ed29b0760dc59v": (13.60, 43.60, "train"),
    "377410f6ab9824dfv": (3.43, 6.42, "validation"),
    "9b89b9dcce7dc85ev": (3.43, 6.42, "test"),
    "13dd786ee6c95e06v": (13.60, 43.60, "test"),
}
COLLECTION = "sentinel-1-rtc"
STAC = f"https://planetarycomputer.microsoft.com/api/stac/v1/collections/{COLLECTION}"
SIZE = 4096


def fetch(data: Path, alias: str, parent: str, expected: dict | None = None) -> Path:
    dest = data / "raw/pc-rtc-candidate-pilot" / alias

    def validate(root):
        if not (root / "receipt.json").is_file():
            return False
        rec = json.loads((root / "receipt.json").read_text())
        if rec["esa_acquisition"] != parent or rec["centre"] != list(SITES[alias][:2]):
            raise ValueError(f"RTC window identity differs for {alias}")
        for band in ("vv", "vh"):
            path = root / f"{band}.tif"
            digest = file_hash(path)
            if digest != rec["assets"][band]["local_sha256"] or (
                expected and digest != expected[band]
            ):
                raise ValueError(f"RTC window checksum mismatch for {alias}/{band}")
        return True

    if dest.exists():
        if not validate(dest):
            raise ValueError(f"incomplete RTC window for {alias}")
        return dest

    def install(root):
        lon, lat, _ = SITES[alias]
        item_id = parent.rsplit("_", 1)[0] + "_rtc"
        item = get_json(STAC + "/items/" + item_id)
        if item["id"] != item_id or item["collection"] != COLLECTION:
            raise ValueError("RTC scene identity mismatch")
        props = item["properties"]
        token = get_json(f"https://planetarycomputer.microsoft.com/api/sas/v1/token/{COLLECTION}")[
            "token"
        ]
        rec: dict[str, Any] = dict(
            product="sentinel-1-rtc-gamma0-linear",
            esa_acquisition=parent,
            item=item_id,
            centre=[lon, lat],
            retrieved_at=datetime.now(UTC).isoformat(),
            assets={},
            size=SIZE,
        )
        with rasterio.Env(
            AZURE_STORAGE_ACCOUNT="sentinel1euwestrtc",
            AZURE_STORAGE_SAS_TOKEN=token,
            GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
            GDAL_HTTP_TIMEOUT="45",
            GDAL_HTTP_MAX_RETRY="3",
            GDAL_HTTP_RETRY_DELAY="2",
            GDAL_HTTP_MULTIRANGE="YES",
        ):
            for band in ("vv", "vh"):
                a = item["assets"][band]
                href = urlparse(a["href"])
                if (
                    href.hostname != "sentinel1euwestrtc.blob.core.windows.net"
                    or href.query
                    or "gamma naught" not in a["description"].lower()
                ):
                    raise ValueError("unexpected RTC asset or radiometry")
                with rasterio.open("/vsiaz" + href.path) as src:
                    if (
                        src.res != (10, 10)
                        or src.dtypes != ("float32",)
                        or src.nodata != -32768
                        or src.crs.to_epsg() != props["proj:epsg"]
                        or list(src.shape) != props["proj:shape"]
                    ):
                        raise ValueError("RTC grid or datatype mismatch")
                    x, y = transform("EPSG:4326", src.crs, [lon], [lat])
                    r, c = src.index(x[0], y[0])
                    win = Window(c - SIZE // 2, r - SIZE // 2, SIZE, SIZE)
                    if win.intersection(Window(0, 0, src.width, src.height)) != win:
                        raise ValueError("RTC review window extends past the source")
                    arr = src.read(1, window=win)
                    if not np.any((arr != src.nodata) & np.isfinite(arr) & (arr > 0)):
                        raise ValueError("no valid RTC radar pixels in pilot window")
                    path = root / f"{band}.tif"
                    with rasterio.open(
                        path,
                        "w",
                        driver="GTiff",
                        width=SIZE,
                        height=SIZE,
                        count=1,
                        dtype="float32",
                        crs=src.crs,
                        transform=src.window_transform(win),
                        tiled=True,
                        blockxsize=256,
                        blockysize=256,
                        compress="deflate",
                        predictor=3,
                        nodata=src.nodata,
                    ) as dst:
                        dst.write(arr, 1)
                    rec["assets"][band] = dict(
                        source_md5=a["file:checksum"],
                        source_bytes=a["file:size"],
                        window=[int(win.col_off), int(win.row_off), SIZE, SIZE],
                        local_sha256=file_hash(path),
                    )
        write_json(root / "receipt.json", rec)

    publish_directory(dest, install, validate)
    return dest


def bridge_check(data, parent, expected, online):
    """Compare registered images from the same overpass. Estimate local offsets on fixed patches."""
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT
    from scipy.signal import correlate

    from ..data.training import TrainingSet
    from .cfar import LAGOS

    alias = LAGOS
    raw = data / "raw/xview3/scenes" / alias / alias
    if not (raw / "VV_dB.tif").is_file():
        return {"status": "unavailable", "reason": "native Lagos imagery absent"}
    if not (data / "raw/pc-rtc-candidate-pilot" / alias).exists() and not online:
        return {"status": "unavailable", "reason": "RTC bridge window absent in offline run"}
    dest = fetch(data, alias, parent, expected)
    results = {}
    with TrainingSet(data, "xview3") as ds:
        ds.verify_xview_bands(alias)
        for band in ("vv", "vh"):
            differences = []
            offsets = []
            correlations = []
            with (
                rasterio.open(dest / f"{band}.tif") as rtc,
                rasterio.open(raw / f"{band.upper()}_dB.tif") as src,
                WarpedVRT(
                    src,
                    crs=rtc.crs,
                    transform=rtc.transform,
                    width=rtc.width,
                    height=rtc.height,
                    resampling=Resampling.nearest,
                ) as native,
            ):
                for row in range(256, SIZE, 512):
                    for col in range(256, SIZE, 512):
                        w = Window(col - 40, row - 40, 80, 80)
                        a = rtc.read(1, window=w)
                        b = native.read(1, window=w, out_dtype="float32", masked=True)
                        if (a <= 0).any() or np.ma.getmaskarray(b).any():
                            continue
                        a = np.clip(10 * np.log10(a), -45, 10)
                        b = np.clip(b.data, -45, 10)
                        differences.append(float(np.median(a - b)))
                        ref = b[8:-8, 8:-8].astype("float64")
                        ref -= ref.mean()
                        refnorm = np.sqrt((ref**2).sum())
                        a = a.astype("float64")
                        kernel = np.ones(ref.shape)

                        def sliding(arr, k):
                            return correlate(arr, k, mode="valid", method="fft")

                        sd = np.sqrt(
                            np.maximum(
                                sliding(a * a, kernel) - sliding(a, kernel) ** 2 / ref.size, 1e-8
                            )
                        )
                        corr = sliding(a, ref) / (sd * max(refnorm, 1e-8))
                        iy, ix = np.unravel_index(corr.argmax(), corr.shape)
                        correlations.append(float(corr[iy, ix]))
                        if corr[iy, ix] >= 0.50:
                            offsets.append(float(np.hypot(iy - 8, ix - 8) * 10))
            results[band] = dict(
                paired_patches=len(differences),
                correlated_patches=len(offsets),
                median_peak_correlation=float(np.median(correlations)) if correlations else None,
                median_offset_m=float(np.median(offsets)) if offsets else None,
                p90_offset_m=float(np.percentile(offsets, 90)) if offsets else None,
                median_rtc_minus_native_db=float(np.median(differences)) if differences else None,
            )
    return dict(status="measured", scene=parent, bands=results)


def window_labels(table, alias, vv):
    """Map reviewed WGS84 positions to this product’s actual grid."""
    labels = table[(table.scene_id == alias) & table.source.isin(["manual", "ais/manual"])].copy()
    xs, ys = transform(
        "EPSG:4326", vv.crs, labels.detect_lon.to_numpy(), labels.detect_lat.to_numpy()
    )
    labels["row"], labels["col"] = rasterio.transform.rowcol(vv.transform, xs, ys)
    labels = labels[
        (labels.row >= 0) & (labels.row < vv.height) & (labels.col >= 0) & (labels.col < vv.width)
    ].copy()
    labels["target"] = labels.is_vessel.map({True: "vessel", False: "non_vessel"}).fillna("unknown")
    labels["shore_km"] = labels.distance_from_shore_km.where(
        labels.distance_from_shore_km.between(0, 9998)
    )
    labels = labels.rename(columns={"detect_id": "review_id", "source": "annotation_source"})
    labels = labels[["review_id", "row", "col", "target", "annotation_source", "shore_km"]]
    labels["domain"] = "outside_water_search"
    labels["worldcover"] = 0
    labels["owi"] = -32768
    return labels


def run(data: Path, out: Path, online: bool = False) -> dict:
    from contextlib import ExitStack

    import pandas as pd
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT
    from rasterio.warp import transform_bounds

    from ..data.catalog import Scene, bounds
    from ..data.contracts import Origin, acquisition_group, sensing_interval
    from ..data.training import Manifest
    from .candidates import export, fit_policy, scan_grid, worldcover

    pins_path = data / "splits/candidate-rtc-inputs.json"
    pins = json.loads(pins_path.read_text())
    manifest_path = data / "splits/training-v1.json"
    manifest = Manifest.model_validate_json(manifest_path.read_bytes())
    label_file = "raw/xview3/validation.csv"
    if file_hash(data / label_file) != manifest.sha256[label_file]:
        raise ValueError("reviewed labels differ from the training manifest")
    table = pd.read_csv(data / label_file, low_memory=False)
    mapping = data / "raw/xview3/ESA_xView3_sceneName_mapping.csv"
    if file_hash(mapping) != pins["mapping_sha256"]:
        raise ValueError("xView3 to ESA acquisition mapping checksum mismatch")
    parents = pd.read_csv(mapping).set_index("XVIEW3_SCENENAME").ESA_SCENENAME
    groups = [acquisition_group(parents[a]) for a in SITES]
    if len(set(groups)) != len(groups):
        raise ValueError("repeated acquisition group in RTC experiment")
    cover_path = data / "splits/candidate-v2-inputs.json"
    cover_pins = json.loads(cover_path.read_text())

    def read(alias):
        centre_x, _, role = SITES[alias]
        parent = parents[alias]
        if role != manifest.split(parent):
            raise ValueError("RTC role conflicts with the pinned acquisition split")
        dest = data / "raw/pc-rtc-candidate-pilot" / alias
        if not dest.is_dir() and not online:
            raise ValueError(f"missing RTC window for {alias}; use --online to fetch")
        fetch(data, alias, parent, pins["windows"][alias])
        receipt = json.loads((dest / "receipt.json").read_text())
        # Each chosen window falls within one published WorldCover tile.
        tile = "N06E003" if centre_x < 10 else "N42E012"
        wc = worldcover(data, cover_pins, tile, online)
        if wc is None:
            raise ValueError("missing WorldCover tile for RTC study window")
        with ExitStack() as stack:
            vv, vh = (stack.enter_context(rasterio.open(dest / f"{b}.tif")) for b in ("vv", "vh"))
            if vv.transform != vh.transform or vv.shape != vh.shape or vv.crs != vh.crs:
                raise ValueError("RTC polarisation grid mismatch")
            extent = transform_bounds(vv.crs, "EPSG:4326", *vv.bounds)
            cover = stack.enter_context(rasterio.open(wc))
            if not (
                cover.bounds.left <= extent[0] < extent[2] <= cover.bounds.right
                and cover.bounds.bottom <= extent[1] < extent[3] <= cover.bounds.top
            ):
                raise ValueError("WorldCover tile does not cover the RTC study window")
            warped = stack.enter_context(
                WarpedVRT(
                    cover,
                    crs=vv.crs,
                    transform=vv.transform,
                    width=vv.width,
                    height=vv.height,
                    resampling=Resampling.nearest,
                )
            )
            scene = Scene(
                id=parent,
                alias=alias,
                time=sensing_interval(parent),
                bounds=bounds(extent),
                extent_kind="raster_envelope",
                bands=("VV", "VH"),
                crs=str(vv.crs),
                width=vv.width,
                height=vv.height,
                origin=Origin(
                    source=COLLECTION,
                    asset=receipt["item"],
                    product=receipt["product"],
                    revision=pins["windows"][alias]["vv"],
                ),
            )
            labels = window_labels(table, alias, vv)
            return scan_grid(scene, labels, vv, vh, None, [warped], True)

    bridge = next(a for a, s in SITES.items() if s[2] == "bridge")
    write_json(
        out / "bridge.json", bridge_check(data, parents[bridge], pins["windows"][bridge], online)
    )
    train = [read(a) for a, s in SITES.items() if s[2] == "train"]
    val = read(next(a for a, s in SITES.items() if s[2] == "validation"))
    tests = [a for a, s in SITES.items() if s[2] == "test"]
    frozen = fit_policy(
        train,
        val,
        out,
        dict(
            product="sentinel-1-rtc-gamma0-linear",
            transformation="10 log10 of positive linear power; nearest-neighbour WorldCover",
            rtc_inputs_sha256=file_hash(pins_path),
            coastal_inputs_sha256=file_hash(cover_path),
            training_manifest_sha256=file_hash(manifest_path),
            development=[x.scene.id for x in [*train, val]],
            evaluation=[parents[a] for a in tests],
        ),
    )
    metrics = {}
    for s in [*train, val]:
        metrics[s.scene.alias] = export(s, frozen, out / s.scene.alias)
    for alias in tests:
        metrics[alias] = export(read(alias), frozen, out / alias)
    write_json(out / "summary.json", metrics)
    return metrics
