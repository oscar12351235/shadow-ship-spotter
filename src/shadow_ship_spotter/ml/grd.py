"""Exact xView3 parent GRD windows from Planetary Computer: calibration, geolocation and water.

The application reads Planetary Computer GRD in its native radar grid. These helpers give the
candidate experiments the same product. Each window comes from the identical ESA product that
xView3 annotated, verified by its full name including the unique suffix.
"""

from __future__ import annotations

import json
import math
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
import rasterio
from rasterio.control import GroundControlPoint
from rasterio.windows import Window
from rasterio.windows import from_bounds as window_from_bounds
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import map_coordinates

from ..data.catalog import ASSET_HOST, COLLECTION, STAC, pc_asset
from ..data.download import download, file_hash
from ..data.http import USER_AGENT, get_json, transfer
from ..data.storage import publish_directory, write_json

ROOT = "raw/pc-grd-candidate-pilot"
PRODUCT = "s1-grd-sigma0-db"
BANDS = ("vv", "vh")
ANNOTATIONS = ("calibration", "noise")
FILES = (
    *(f"{b}.tif" for b in BANDS),
    *(f"{k}-{b}.xml" for k in ANNOTATIONS for b in BANDS),
)
# Keep non-positive power (rare without noise subtraction) valid at -50 dB, below any vessel.
POWER_FLOOR = 1e-5
GEOID_URL = "https://cdn.proj.org/us_nga_egm96_15.tif"  # NGA EGM96, 15 arc-minute, public domain
WORLDCOVER = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/"
WORLDCOVER_MAP = "v100/2020/map/"


def choose_window(
    rows: np.ndarray, cols: np.ndarray, width: int, height: int, size: int, step: int = 256
) -> tuple[int, int]:
    """Top-left (col, row) of the size x size window holding most of the given centres.

    Offsets lie on a fixed lattice, clamped to the raster. Ties go to the smallest row, then
    column, so the choice is reproducible from the label file alone.
    """
    if size > min(width, height):
        raise ValueError("window larger than the parent raster")
    rows, cols = np.asarray(rows), np.asarray(cols)
    ys = sorted({*range(0, height - size + 1, step), height - size})
    xs = sorted({*range(0, width - size + 1, step), width - size})
    best = (-1, 0, 0)
    for y in ys:
        inside = cols[(rows >= y) & (rows < y + size)]
        for x in xs:
            n = int(((inside >= x) & (inside < x + size)).sum())
            if n > best[0]:
                best = (n, y, x)
    return best[2], best[1]


def _identity(root: Path, parent: str, window: list[int], expected: dict | None) -> bool:
    receipt = root / "receipt.json"
    if not receipt.is_file():
        return False
    rec = json.loads(receipt.read_text())
    if rec["esa_acquisition"] != parent or rec["window"] != window:
        raise ValueError(f"GRD window identity differs for {root.name}")
    digests = {name: file_hash(root / name) for name in FILES}
    if digests != {k: v["sha256"] for k, v in rec["files"].items()}:
        raise ValueError(f"GRD window checksum mismatch for {root.name}")
    if expected is not None and digests != expected:
        raise ValueError(f"GRD window differs from its pinned inputs for {root.name}")
    return True


def fetch(
    data: Path,
    alias: str,
    parent: str,
    window: list[int],
    expected: dict | None = None,
    root: str = ROOT,
) -> Path:
    """Install one native window with its calibration and noise annotation, or verify it.

    ``expected`` pins the file digests (experiments); without it the receipt's own digests are
    still checked on every reuse (inference windows under another ``root``).
    """
    dest = data / root / alias

    def validate(root: Path) -> bool:
        return _identity(root, parent, window, expected)

    def install(root: Path) -> None:
        item_id = parent.rsplit("_", 1)[0]
        item = get_json(f"{STAC}/collections/{COLLECTION}/items/{item_id}")
        if item.get("id") != item_id or any(pc_asset(item, b)[0] != parent for b in BANDS):
            raise ValueError(f"Planetary Computer product differs from xView3 parent {parent}")
        width, height = item["properties"]["s1:shape"]
        token = get_json(f"https://planetarycomputer.microsoft.com/api/sas/v1/token/{COLLECTION}")[
            "token"
        ].lstrip("?")
        col, row, w, h = window
        win = Window(col, row, w, h)
        if win.intersection(Window(0, 0, width, height)) != win:
            raise ValueError("GRD window extends past the parent raster")
        rec: dict[str, Any] = dict(
            product="s1-grd-dn",
            esa_acquisition=parent,
            item=item_id,
            window=window,
            shape=[width, height],
            retrieved_at=datetime.now(UTC).isoformat(),
            files={},
        )
        with rasterio.Env(
            AZURE_STORAGE_ACCOUNT="sentinel1euwest",
            AZURE_STORAGE_SAS_TOKEN=token,
            GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
            GDAL_HTTP_TIMEOUT="60",
            GDAL_HTTP_MAX_RETRY="4",
            GDAL_HTTP_RETRY_DELAY="2",
            GDAL_HTTP_MULTIRANGE="YES",
        ):
            for band in BANDS:
                _, href = pc_asset(item, band)
                with rasterio.open("/vsiaz" + urlparse(href).path) as src:
                    gcps, crs = src.gcps
                    if (
                        src.dtypes != ("uint16",)
                        or (src.width, src.height) != (width, height)
                        or not gcps
                        or str(crs) != "EPSG:4326"
                    ):
                        raise ValueError("unexpected GRD sample type, size or georeferencing")
                    points = [[p.row, p.col, p.x, p.y, p.z] for p in gcps]
                    if rec.setdefault("gcps", points) != points:
                        raise ValueError("polarisations carry different control points")
                    arr = src.read(1, window=win)
                shifted = [
                    GroundControlPoint(row=r - row, col=c - col, x=x, y=y, z=z)
                    for r, c, x, y, z in points
                ]
                with rasterio.open(
                    root / f"{band}.tif",
                    "w",
                    driver="GTiff",
                    width=w,
                    height=h,
                    count=1,
                    dtype="uint16",
                    gcps=shifted,
                    crs=crs,
                    tiled=True,
                    blockxsize=512,
                    blockysize=512,
                    compress="deflate",
                    predictor=2,
                ) as dst:
                    dst.write(arr, 1)
            for kind in ANNOTATIONS:
                for band in BANDS:
                    href = item["assets"][f"schema-{kind}-{band}"]["href"]
                    u = urlparse(href)
                    folder, name = u.path.split("/")[-2:]
                    if (
                        u.netloc != ASSET_HOST
                        or u.query
                        or f"/{parent}/annotation/calibration/" not in u.path
                        or (folder, name) != ("calibration", f"{kind}-iw-{band}.xml")
                    ):
                        raise ValueError(f"unexpected {kind} annotation for {parent}")
                    body = transfer(
                        urllib.request.Request(
                            f"{href}?{token}", headers={"User-Agent": USER_AGENT}
                        ),
                        lambda r: r.read(30_000_001),
                    )
                    if len(body) > 30_000_000:
                        raise ValueError("annotation exceeded size limit")
                    header = ET.fromstring(body).find("adsHeader")
                    if header is None or header.findtext("polarisation") != band.upper():
                        raise ValueError(f"{kind} annotation polarisation differs")
                    (root / f"{kind}-{band}.xml").write_bytes(body)
        rec["files"] = {name: {"sha256": file_hash(root / name)} for name in FILES}
        write_json(root / "receipt.json", rec)

    publish_directory(dest, install, validate)
    return dest


def _floats(element: ET.Element, tag: str) -> np.ndarray:
    text = element.findtext(tag)
    if text is None:
        raise ValueError(f"annotation vector lacks {tag}")
    return np.array(text.split(), dtype="float64")


def _vector_grid(root: ET.Element, vectors: str, value: str, rows, cols) -> np.ndarray:
    """Linear along range within each annotated line, then linear between annotated lines."""
    found = root.find(vectors)
    if found is None or not len(found):
        raise ValueError(f"annotation lacks {vectors}")
    lines = np.array([int(v.findtext("line", "")) for v in found])
    if len(lines) < 2 or np.any(np.diff(lines) <= 0):
        raise ValueError("annotation lines must increase")
    along = np.stack(
        [np.interp(cols, _floats(v, "pixel"), _floats(v, value)) for v in found]
    ).astype("float64")
    i = np.clip(np.searchsorted(lines, rows, side="right") - 1, 0, len(lines) - 2)
    t = np.clip((rows - lines[i]) / (lines[i + 1] - lines[i]), 0, 1)[:, None]
    return (along[i] * (1 - t) + along[i + 1] * t).astype("float32")


def _azimuth_noise(root: ET.Element, rows, cols) -> np.ndarray:
    out = np.ones((len(rows), len(cols)), dtype="float32")
    blocks = root.find("noiseAzimuthVectorList")
    for block in blocks if blocks is not None else ():
        l0, l1 = (int(block.findtext(k, "")) for k in ("firstAzimuthLine", "lastAzimuthLine"))
        p0, p1 = (int(block.findtext(k, "")) for k in ("firstRangeSample", "lastRangeSample"))
        r = (rows >= l0) & (rows <= l1)
        c = (cols >= p0) & (cols <= p1)
        if r.any() and c.any():
            values = np.interp(rows[r], _floats(block, "line"), _floats(block, "noiseAzimuthLut"))
            out[np.ix_(r, c)] = values[:, None]
    return out


def sigma0_db(
    dn: np.ndarray, calibration: bytes, row0: int, col0: int, noise: bytes | None = None
) -> np.ndarray:
    """Calibrated sigma-nought in dB; zero DN (no data) becomes NaN.

    sigma0 = DN^2 / A_sigma^2 from the product's own calibration annotation. With ``noise``,
    the annotated thermal noise (range x azimuth, Sentinel-1 IPF 2.9 and later) is subtracted
    first. The experiments leave it in. Over water in three overpasses that xView3 also
    processed, calibration-only values exceeded xView3's by 0.9 to 2.8 dB (VV) and 2.5 to
    3.1 dB (VH). Noise subtraction matched bright VV water within 0.2 dB but fell 2.3 dB below
    where water sat at the noise level (Lagos) and 2.5 to 5.2 dB below in VH. It also drives
    dark water to non-positive power.
    """
    rows = row0 + np.arange(dn.shape[0])
    cols = col0 + np.arange(dn.shape[1])
    gain = _vector_grid(
        ET.fromstring(calibration), "calibrationVectorList", "sigmaNought", rows, cols
    )
    power = dn.astype("float32") ** 2
    if noise is not None:
        noi = ET.fromstring(noise)
        floor = _vector_grid(noi, "noiseRangeVectorList", "noiseRangeLut", rows, cols)
        power = power - floor * _azimuth_noise(noi, rows, cols)
    db = (10 * np.log10(np.maximum(power / gain**2, POWER_FLOOR))).astype("float32")
    db[dn == 0] = np.nan
    return db


def noise_equivalent_db(noise: bytes, calibration: bytes, row0: int, col0: int, shape):
    """Annotated thermal noise expressed as sigma-nought dB (the noise-equivalent level)."""
    rows, cols = row0 + np.arange(shape[0]), col0 + np.arange(shape[1])
    noi = ET.fromstring(noise)
    gain = _vector_grid(
        ET.fromstring(calibration), "calibrationVectorList", "sigmaNought", rows, cols
    )
    floor = _vector_grid(noi, "noiseRangeVectorList", "noiseRangeLut", rows, cols)
    return (10 * np.log10(floor * _azimuth_noise(noi, rows, cols) / gain**2)).astype("float32")


EARTH_RADIUS_M = 6_371_000.0


def iw_incidence_deg(fraction: np.ndarray) -> np.ndarray:
    """Sentinel-1 IW incidence angle across the GRD swath (0 = near range, 1 = far range).

    Fitted to the Lagos product annotation (30.8 to 46.0 degrees). It matched the annotated
    angles of four other xView3 products, from 25,364 to 26,732 pixels wide, within about 1 degree.
    """
    f = np.asarray(fraction, dtype="float64")
    return 30.804 + 17.693 * f - 2.532 * f**2


class Geolocation:
    """Bilinear interpolation of the product's rectilinear grid of WGS84 control points.

    Control points use native pixel indices, so a label's integer row and column map directly.
    The half-pixel convention is uncertain by at most 5 m.

    Sentinel-1 places each control point at terrain height. Interpolating between a coastal
    mountain and the sea then misplaces sea pixels: by a median 670 m for reviewed vessels whose
    four surrounding points spanned more than 500 m of height. With ``sea_level`` (the default)
    each point is first moved to the water surface that the same pixel would image. At one
    slant range, a point raised by dz lies dz x cot(incidence) further from the sensor, so the
    shift is that distance back along ground range. Sea control points are annotated at
    ellipsoid height 0, while mean sea level is the geoid (about +20 m off Lagos, +40 m in the
    North Sea). With a ``geoid`` (EGM96 undulation in metres), dz = z - N; without one, the
    water surface is taken as the ellipsoid. Tides and sea-surface topography are ignored.
    """

    def __init__(self, gcps: list[list[float]], sea_level: bool = True, geoid=None):
        g = np.asarray(gcps, dtype="float64")
        lines, pixels = np.unique(g[:, 0]), np.unique(g[:, 1])
        if len(lines) * len(pixels) != len(g) or len(lines) < 2 or len(pixels) < 2:
            raise ValueError("expected a complete rectilinear control-point grid")
        values = np.full((len(lines), len(pixels), 3), np.nan)
        values[np.searchsorted(lines, g[:, 0]), np.searchsorted(pixels, g[:, 1])] = g[:, 2:5]
        if np.isnan(values).any() or np.ptp(values[..., 0]) > 90:
            raise ValueError("incomplete control points or antimeridian crossing")
        lon, lat, z = values[..., 0], values[..., 1], values[..., 2]
        if sea_level:
            scale = np.pi / 180 * EARTH_RADIUS_M
            east = np.gradient(lon, axis=1) * scale * np.cos(np.radians(lat))
            north = np.gradient(lat, axis=1) * scale
            norm = np.hypot(east, north)
            if (norm <= 0).any():
                raise ValueError("degenerate control-point spacing along range")
            theta = np.radians(iw_incidence_deg(pixels / pixels.max()))[None, :]
            if geoid is not None:
                z = z - geoid(lon, lat)
            shift = -z / np.tan(theta)  # towards near range
            lon = lon + shift * east / norm / (scale * np.cos(np.radians(lat)))
            lat = lat + shift * north / norm / scale
        self._f = RegularGridInterpolator(
            (lines, pixels), np.stack([lon, lat], axis=-1), bounds_error=False, fill_value=None
        )

    def __call__(self, rows, cols) -> tuple[np.ndarray, np.ndarray]:
        rows, cols = np.broadcast_arrays(np.asarray(rows, float), np.asarray(cols, float))
        out = self._f(np.column_stack([rows.ravel(), cols.ravel()]))
        return out[:, 0].reshape(rows.shape), out[:, 1].reshape(rows.shape)


class Geoid:
    """Bilinear EGM96 undulation (metres above the WGS84 ellipsoid) from the PROJ grid."""

    def __init__(self, path: Path):
        with rasterio.open(path) as src:
            if src.crs.to_epsg() != 4979 or src.count != 1:
                raise ValueError("expected the EPSG:4979 to EGM96 vertical offset grid")
            values = src.read(1).astype("float64")
            t = src.transform
        lats = t.f + t.e * (np.arange(values.shape[0]) + 0.5)
        lons = t.c + t.a * (np.arange(values.shape[1]) + 0.5)
        if t.e < 0:
            lats, values = lats[::-1], values[::-1]
        self._f = RegularGridInterpolator((lats, lons), values, bounds_error=False, fill_value=None)

    def __call__(self, lon, lat) -> np.ndarray:
        lon, lat = np.broadcast_arrays(np.asarray(lon, float), np.asarray(lat, float))
        return self._f(np.column_stack([lat.ravel(), lon.ravel()])).reshape(lon.shape)


def geoid_grid(data: Path, pin: dict | None, online: bool) -> Path:
    path = data / "raw/geoid" / "us_nga_egm96_15.tif"
    if path.exists() or online:
        return download(
            GEOID_URL,
            path,
            pin["size"] if pin else None,
            checksum=("sha256", pin["sha256"]) if pin else None,
        )
    raise ValueError("missing pinned EGM96 grid; use --online to fetch it")


def metres_between(lon0, lat0, lon1, lat1) -> np.ndarray:
    """Haversine distance on a 6,371 km sphere."""
    p0, p1 = np.radians(lat0), np.radians(lat1)
    a = (
        np.sin((p1 - p0) / 2) ** 2
        + np.cos(p0) * np.cos(p1) * np.sin(np.radians(np.asarray(lon1) - lon0) / 2) ** 2
    )
    return 2 * 6_371_000 * np.arcsin(np.sqrt(a))


def tile_name(lon: float, lat: float) -> str:
    """WorldCover 3 x 3 degree tile containing the point, named by its south-west corner."""
    y, x = 3 * math.floor(lat / 3), 3 * math.floor(lon / 3)
    return f"{'N' if y >= 0 else 'S'}{abs(y):02d}{'E' if x >= 0 else 'W'}{abs(x):03d}"


def tile_codes(lon, lat) -> np.ndarray:
    """Vectorised tile identity: 1000 x south edge index + west edge index, in 3-degree steps."""
    return np.floor(np.asarray(lat) / 3).astype(int) * 1000 + np.floor(np.asarray(lon) / 3).astype(
        int
    )


def code_of(tile: str) -> int:
    lat = int(tile[1:3]) * (1 if tile[0] == "N" else -1)
    lon = int(tile[4:7]) * (1 if tile[3] == "E" else -1)
    return (lat // 3) * 1000 + lon // 3


def tiles_for(lon: np.ndarray, lat: np.ndarray) -> list[str]:
    return sorted({tile_name(x, y) for x, y in zip(lon.ravel(), lat.ravel(), strict=True)})


def worldcover_listing(tile: str) -> dict | None:
    """The publisher's object for a tile, or None when its grid cell contains no land."""
    name = f"ESA_WorldCover_10m_2020_v100_{tile}_Map.tif"
    xml = transfer(
        urllib.request.Request(
            f"{WORLDCOVER}?list-type=2&prefix={WORLDCOVER_MAP}{name}",
            headers={"User-Agent": USER_AGENT},
        ),
        lambda r: r.read(1_000_000),
    )
    ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
    keys = ET.fromstring(xml).findall("s3:Contents", ns)
    hits = [k for k in keys if k.findtext("s3:Key", namespaces=ns) == WORLDCOVER_MAP + name]
    if not hits:
        return None
    return dict(file=name, size=int(hits[0].findtext("s3:Size", namespaces=ns) or 0))


def worldcover_tile(data: Path, pin: dict, online: bool) -> Path:
    path = data / "raw/worldcover-2020-v100" / pin["file"]
    if path.exists() or online:
        return download(
            WORLDCOVER + WORLDCOVER_MAP + pin["file"],
            path,
            pin["size"],
            checksum=("sha256", pin["sha256"]) if pin.get("sha256") else None,
        )
    raise ValueError(f"missing pinned {pin['file']}; use --online to fetch WorldCover")


def lattice(geo: Geolocation, row0: int, col0: int, height: int, width: int, step: int = 32):
    """Longitude/latitude at every pixel from a coarse lattice, one row strip at a time."""
    rl = row0 + np.arange(0, height + step, step)
    cl = col0 + np.arange(0, width + step, step)
    lon, lat = geo(rl[:, None], cl[None, :])

    def strips(rows: int = 512):
        cc = np.arange(width) / step
        for y in range(0, height, rows):
            rr = np.arange(y, min(y + rows, height)) / step
            coords = np.stack(np.broadcast_arrays(rr[:, None], cc[None, :]))
            yield y, (
                map_coordinates(lon, coords, order=1, mode="nearest"),
                map_coordinates(lat, coords, order=1, mode="nearest"),
            )

    return (lon, lat), strips


def water_layers(
    geo: Geolocation, window: list[int], tiles: dict[str, Path | None]
) -> tuple[np.ndarray, np.ndarray]:
    """WorldCover classes on the radar grid, plus an ocean fallback for unclassified pixels.

    Returns (cover, fallback). Cover is 0 where WorldCover supplies no class: beyond its
    coastal buffer (in the Lagos window, every such pixel lay at least 33 km from mapped land,
    with sea-level backscatter) and in 3-degree cells without land, for which the publisher
    has no tile. The fallback marks exactly those pixels as ocean (0) and everything else
    -32768, the role the native product's ocean mask plays in ``candidates.water_domain``.
    """
    col0, row0, width, height = window
    (lon_c, lat_c), strips = lattice(geo, row0, col0, height, width)
    cover = np.zeros((height, width), dtype="uint8")
    sources = []
    for tile, path in tiles.items():
        if path is None:
            continue
        src = rasterio.open(path)
        west, south = max(lon_c.min() - 0.01, src.bounds.left), max(
            lat_c.min() - 0.01, src.bounds.bottom
        )
        east, north = min(lon_c.max() + 0.01, src.bounds.right), min(
            lat_c.max() + 0.01, src.bounds.top
        )
        if west >= east or south >= north:
            src.close()
            continue
        w = window_from_bounds(west, south, east, north, src.transform)
        w = w.round_offsets().round_lengths().intersection(Window(0, 0, src.width, src.height))
        sources.append((tile, src.read(1, window=w), src.window_transform(w), src))
    try:
        for y, (lon, lat) in strips():
            codes = tile_codes(lon, lat)
            for tile, arr, transform, _ in sources:
                inside = codes == code_of(tile)
                if not inside.any():
                    continue
                r, c = rasterio.transform.rowcol(transform, lon[inside], lat[inside])
                r, c = np.asarray(r), np.asarray(c)
                ok = (r >= 0) & (r < arr.shape[0]) & (c >= 0) & (c < arr.shape[1])
                strip = cover[y : y + len(lon)]
                values = np.zeros(inside.sum(), dtype="uint8")
                values[ok] = arr[r[ok], c[ok]]
                strip[inside] = values
    finally:
        for *_, src in sources:
            src.close()
    fallback = np.where(cover == 0, 0, -32768).astype("int16")
    return cover, fallback


class ArrayBand:
    """The small rasterio read interface used by the candidate scanner, over an array."""

    def __init__(self, array: np.ndarray):
        self.array = array
        self.height, self.width = array.shape

    def read(self, index: int, window: Window, masked: bool = False, out_dtype=None):
        part = self.array[window.toslices()]
        if out_dtype is not None:
            part = part.astype(out_dtype)
        return np.ma.masked_invalid(part) if masked else part
