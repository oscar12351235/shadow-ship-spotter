"""North Sea reveal: radar detections compared with Danish AIS at the overpass, on a map.

The one historical case with reviewed radar labels, a frozen detector and raw AIS for the same
instant: xView3 acquisition ``fc2f57371370c521v`` (28 September 2020, 17:18 UTC), its pinned
Planetary Computer GRD window, the frozen v3 ranker, and the Danish Maritime Authority's
received positions for that day.

Every detection gets one of three statuses:

- **matched**: an AIS position, interpolated to the instant its pixel row was imaged and moved
  by the predicted radar displacement of a moving target, lies within the gate;
- **unmatched**: no such position, in an area with demonstrated AIS reception;
- **insufficient AIS information**: reception there is not demonstrated, or a vessel with a
  stale report could be the target;
- **fixed structure**: unmatched, and within 150 m of offshore infrastructure that Global
  Fishing Watch mapped from Sentinel-1 within a month of the overpass (wind turbines here).

An unmatched detection is not evidence of illegal activity, nationality or a disabled
transponder. Small vessels need not carry AIS, and Danish shore receivers do not see everything.
"""

from __future__ import annotations

import base64
import io
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import cKDTree

from ..data.download import file_hash
from ..data.storage import write_json
from . import grd
from .cfar import assign

ALIAS = "fc2f57371370c521v"
AIS_FILE = "raw/danish_ais/2020-09-28/aisdk-2020-09-28.csv.gz"
AIS_SHA256 = "7d37db9d93a7c6018a422774801fcf2f2aaa903b346b695254e5b595974a0efd"
FROZEN = "processed/ml-pilot/v3/candidate-grd/frozen-v3_many_acquisitions.json"
HALF_WINDOW_S = 30 * 60  # AIS reports used: +-30 minutes around the overpass
MAX_BRACKET_S = 10 * 60  # linear interpolation between reports at most this far apart
MAX_EXTRAPOLATE_S = 3 * 60  # dead reckoning from one report at most this far from the instant
GATE_M = 300.0
INFRA_FILE = "raw/gfw_paolo2024/analysis/offshore_infrastructure_v20231106.csv.zip"
INFRA_URL = "https://ndownloader.figshare.com/files/43801560"
INFRA_BYTES, INFRA_MD5 = 11_979_915, "65a33e727d0364032fd3c5affb186e40"
# 240 of 250 reviewed non-vessels in this window lie within 150 m of a GFW structure; the
# nearest reviewed vessel lies 3.5 km away (10th percentile).
INFRA_RADIUS_M = 150.0
COVERAGE_RADIUS_M = 10_000.0
COVERAGE_MAX_INTERVAL_S = 60.0
# Sentinel-1 orbit: mean altitude and inertial speed (ESA Sentinel-1 user handbook).
ORBIT_ALTITUDE_M = 693_000.0
SATELLITE_SPEED_MS = 7_590.0
EARTH_RADIUS_M = grd.EARTH_RADIUS_M
KNOT_MS = 1852 / 3600


def slant_range_m(incidence_deg) -> np.ndarray:
    """Slant range from a spherical Earth and circular orbit, given the incidence angle."""
    theta = np.radians(incidence_deg)
    orbit = EARTH_RADIUS_M + ORBIT_ALTITUDE_M
    look = np.arcsin(EARTH_RADIUS_M / orbit * np.sin(theta))
    central = theta - look
    return np.sqrt(EARTH_RADIUS_M**2 + orbit**2 - 2 * EARTH_RADIUS_M * orbit * np.cos(central))


@dataclass
class Frame:
    """Local east/north metres around the window centre, and the radar's own directions."""

    lon0: float
    lat0: float

    def xy(self, lon, lat) -> np.ndarray:
        k = np.pi / 180 * EARTH_RADIUS_M
        x = (np.asarray(lon) - self.lon0) * k * np.cos(np.radians(self.lat0))
        y = (np.asarray(lat) - self.lat0) * k
        return np.column_stack([x, y])


class Geometry:
    """Forward and inverse mapping between window pixels and local metres, plus radar axes."""

    def __init__(self, window: Any, step: int = 32):
        self.w = window
        h, wd = window.height, window.width
        lon_c, lat_c = window.lonlat(np.array([h // 2]), np.array([wd // 2]))
        self.frame = Frame(float(lon_c[0]), float(lat_c[0]))
        rr, cc = np.meshgrid(
            np.arange(-step, h + 2 * step, step),
            np.arange(-step, wd + 2 * step, step),
            indexing="ij",
        )
        lon, lat = window.lonlat(rr.ravel(), cc.ravel())
        self._inverse = LinearNDInterpolator(
            self.frame.xy(lon, lat), np.column_stack([rr.ravel(), cc.ravel()])
        )
        self.width_parent = window.receipt["shape"][0]

    def xy(self, rows, cols) -> np.ndarray:
        lon, lat = self.w.lonlat(np.asarray(rows, float), np.asarray(cols, float))
        return self.frame.xy(lon, lat)

    def pixel(self, xy: np.ndarray) -> np.ndarray:
        return self._inverse(xy)

    def axes(self, rows, cols) -> tuple[np.ndarray, np.ndarray]:
        """Unit vectors of increasing column (ground range, away from the radar) and row
        (azimuth, the direction of flight, because lines are written in time order)."""
        rows, cols = np.asarray(rows, float), np.asarray(cols, float)
        p = self.xy(rows, cols)
        er = self.xy(rows, cols + 10) - p
        ea = self.xy(rows + 10, cols) - p
        return (
            er / np.linalg.norm(er, axis=1, keepdims=True),
            ea / np.linalg.norm(ea, axis=1, keepdims=True),
        )

    def incidence(self, cols) -> np.ndarray:
        return grd.iw_incidence_deg(
            (np.asarray(cols, float) + self.w.col0) / (self.width_parent - 1)
        )


def row_times(window, rows) -> np.ndarray:
    """UTC seconds of each absolute line, from the calibration annotation's azimuth times."""
    import xml.etree.ElementTree as ET

    root = ET.parse(window.root / "calibration-vv.xml").getroot()
    vectors = root.find("calibrationVectorList")
    if vectors is None:
        raise ValueError("calibration annotation lacks azimuth times")
    lines, times = [], []
    for v in vectors:
        lines.append(int(v.findtext("line", "")))
        t = datetime.fromisoformat(v.findtext("azimuthTime", "")).replace(tzinfo=UTC)
        times.append(t.timestamp())
    return np.interp(np.asarray(rows, float) + window.row0, lines, times)


def read_ais(
    data: Path,
    bbox: tuple[float, float, float, float],
    t0: float,
    t1: float,
    path: str = AIS_FILE,
    sha256: str = AIS_SHA256,
):
    """Class A/B positions with nine-digit MMSIs inside a lon/lat box and a UTC interval.

    The Danish CSV has no timezone. The archived-AIS check found 114 of 115 independent
    LSEG fixes agreeing within 10 s and about 100 m when read as UTC, so it is read as UTC.
    """
    source = data / path
    if file_hash(source) != sha256:
        raise ValueError("Danish AIS day file differs from its pinned digest")
    cols = {
        "# Timestamp": "time",
        "Type of mobile": "transponder",
        "MMSI": "mmsi",
        "Latitude": "lat",
        "Longitude": "lon",
        "Navigational status": "status",
        "SOG": "sog_kn",
        "COG": "cog_deg",
        "Name": "name",
        "Ship type": "ship_type",
        "Length": "length_m",
    }
    west, south, east, north = bbox
    parts = []
    for chunk in pd.read_csv(source, usecols=list(cols), chunksize=2_000_000, low_memory=False):
        c = chunk.rename(columns=cols)
        c = c[
            c.transponder.isin(["Class A", "Class B"])
            & c.mmsi.between(100_000_000, 999_999_999)
            & c.lon.between(west, east)
            & c.lat.between(south, north)
        ]
        if len(c):
            t = pd.to_datetime(c.time, format="%d/%m/%Y %H:%M:%S", utc=True)
            c = c.assign(t=t.astype("int64") / 1e9)
            parts.append(c[(c.t >= t0) & (c.t <= t1)])
    ais = pd.concat(parts, ignore_index=True).drop_duplicates(["mmsi", "t", "lon", "lat"])
    ais.loc[~ais.sog_kn.between(0, 102.2), "sog_kn"] = np.nan
    ais.loc[~ais.cog_deg.between(0, 359.9), "cog_deg"] = np.nan
    return ais.sort_values(["mmsi", "t"]).reset_index(drop=True)


def track_positions(ais: pd.DataFrame, frame: Frame, when) -> pd.DataFrame:
    """Each vessel's position and velocity at ``when(mmsi, xy)`` seconds.

    Linear interpolation between the reports either side of the instant if they are at most
    ten minutes apart; otherwise dead reckoning with SOG/COG from a report within three
    minutes. Vessels with neither are kept as ``stale`` with their nearest report.
    """
    out = []
    xy_all = frame.xy(ais.lon.to_numpy(), ais.lat.to_numpy())
    ais = ais.assign(x=xy_all[:, 0], y=xy_all[:, 1])
    for mmsi, g in ais.groupby("mmsi", sort=True):
        t = g.t.to_numpy()
        xy = g[["x", "y"]].to_numpy()
        first = g.iloc[0]
        # Image the vessel at the time its own (approximate) row was acquired.
        mid = int(np.argmin(np.abs(t - t.mean())))
        instant = float(when(xy[mid]))
        i = int(np.searchsorted(t, instant))
        before = i - 1 if i > 0 else None
        after = i if i < len(t) else None
        row: dict[str, Any] = dict(
            mmsi=int(mmsi),
            name=first["name"] if isinstance(first["name"], str) else "",
            ship_type=first.ship_type if isinstance(first.ship_type, str) else "",
            transponder=first.transponder,
            length_m=float(g.length_m.max()) if g.length_m.notna().any() else np.nan,
            instant=instant,
            reports=len(g),
            median_interval_s=float(np.median(np.diff(t))) if len(t) > 1 else np.nan,
        )
        nearest = int(np.argmin(np.abs(t - instant)))
        sog = g.sog_kn.to_numpy()[nearest]
        cog = g.cog_deg.to_numpy()[nearest]
        if before is not None and after is not None and t[after] - t[before] <= MAX_BRACKET_S:
            span = t[after] - t[before]
            f = (instant - t[before]) / span if span > 0 else 0.0
            pos = xy[before] + f * (xy[after] - xy[before])
            gap = max(instant - t[before], t[after] - instant)
            method = "interpolated"
            vel = (xy[after] - xy[before]) / span if span > 0 else np.full(2, np.nan)
        elif (
            abs(t[nearest] - instant) <= MAX_EXTRAPOLATE_S and np.isfinite(sog) and np.isfinite(cog)
        ):
            vel = sog * KNOT_MS * np.array([np.sin(np.radians(cog)), np.cos(np.radians(cog))])
            pos = xy[nearest] + vel * (instant - t[nearest])
            gap = abs(instant - t[nearest])
            method = "dead_reckoned"
        else:
            pos, gap, method = xy[nearest], abs(instant - t[nearest]), "stale"
            vel = np.full(2, np.nan)
        # Prefer the reported motion for the radar displacement; fall back to the track.
        if np.isfinite(sog) and np.isfinite(cog):
            vel = sog * KNOT_MS * np.array([np.sin(np.radians(cog)), np.cos(np.radians(cog))])
        row.update(
            x=float(pos[0]),
            y=float(pos[1]),
            vx=float(vel[0]),
            vy=float(vel[1]),
            sog_kn=float(sog) if np.isfinite(sog) else np.nan,
            cog_deg=float(cog) if np.isfinite(cog) else np.nan,
            gap_s=float(gap),
            method=method,
        )
        out.append(row)
    columns = [
        "mmsi",
        "name",
        "ship_type",
        "transponder",
        "length_m",
        "instant",
        "reports",
        "median_interval_s",
        "x",
        "y",
        "vx",
        "vy",
        "sog_kn",
        "cog_deg",
        "gap_s",
        "method",
    ]
    return pd.DataFrame(out, columns=columns)


def radar_displacement(geo: Geometry, xy: np.ndarray, vel: np.ndarray, sign: float = 1.0):
    """Where a moving target appears, relative to where it is (metres, east/north).

    A target closing on the radar at u m/s has its zero-Doppler point delayed by u R / V^2,
    so it appears u R / V metres along the flight direction (R slant range, V satellite speed).
    ``sign`` is checked against reviewed labels in ``doppler_check``.
    """
    pix = geo.pixel(xy)
    er, ea = geo.axes(pix[:, 0], pix[:, 1])
    theta = np.radians(geo.incidence(pix[:, 1]))
    closing = -(vel * er).sum(axis=1) * np.sin(theta)
    shift = sign * slant_range_m(np.degrees(theta)) * closing / SATELLITE_SPEED_MS
    shift = np.where(np.isfinite(shift), shift, 0.0)
    return shift[:, None] * ea, shift


def doppler_check(labels_xy, vessels: pd.DataFrame, geo: Geometry) -> dict:
    """Compare the along-flight offset of reviewed vessels from AIS with the prediction.

    Pairs each reviewed vessel with the nearest interpolated AIS vessel within 1.5 km (before
    any displacement) and measures the along-flight residual. Nearest-neighbour pairs in busy
    water include some wrong pairs, so the comparison uses medians, not least squares.
    """
    ok = vessels[vessels.method != "stale"].reset_index(drop=True)
    if not len(ok) or not len(labels_xy):
        return dict(pairs=0)
    true_xy = ok[["x", "y"]].to_numpy()
    _, predicted = radar_displacement(geo, true_xy, ok[["vx", "vy"]].to_numpy())
    dist, j = cKDTree(true_xy).query(labels_xy, distance_upper_bound=1500)
    keep = np.isfinite(dist)
    if keep.sum() < 3:
        return dict(pairs=int(keep.sum()))
    j = j[keep]
    pix = geo.pixel(true_xy[j])
    _, ea = geo.axes(pix[:, 0], pix[:, 1])
    resid = ((labels_xy[keep] - true_xy[j]) * ea).sum(axis=1)
    pred = predicted[j]
    moving = np.abs(pred) > 30

    def med(x):
        return float(np.median(np.abs(x))) if len(x) else None

    return dict(
        pairs=int(keep.sum()),
        moving_pairs=int(moving.sum()),
        median_abs_along_track_m=dict(
            all_uncorrected=med(resid),
            all_corrected=med(resid - pred),
            moving_uncorrected=med(resid[moving]),
            moving_corrected=med(resid[moving] - pred[moving]),
            moving_opposite_sign=med(resid[moving] + pred[moving]),
        ),
        moving_median_ratio_observed_to_predicted=(
            float(np.median(resid[moving] / pred[moving])) if moving.any() else None
        ),
        moving_pairs_improved=int((np.abs(resid - pred) < np.abs(resid))[moving].sum()),
    )


def reception(ais: pd.DataFrame, frame: Frame) -> cKDTree | None:
    """Positions reported by vessels whose reports arrive at least once a minute (median).

    Moving Class A transponders transmit every 2 to 10 s. A vessel received at least once a
    minute shows that shore receivers hear that stretch of water.
    """
    interval = ais.groupby("mmsi").t.diff()
    regular = interval.groupby(ais.mmsi).transform("median") <= COVERAGE_MAX_INTERVAL_S
    heard = ais[regular.to_numpy()]
    if not len(heard):
        return None
    return cKDTree(frame.xy(heard.lon.to_numpy(), heard.lat.to_numpy()))


def covered(points_xy, tree: cKDTree | None) -> np.ndarray:
    """True within 10 km of a position reported by a regularly received vessel."""
    if tree is None or not len(points_xy):
        return np.zeros(len(points_xy), dtype=bool)
    d, _ = tree.query(points_xy, distance_upper_bound=COVERAGE_RADIUS_M)
    return np.isfinite(d)


def fixed_structures(data: Path, instant: float, frame: Frame, online: bool):
    """GFW offshore infrastructure (Paolo et al. 2024, CC BY 4.0) from the monthly composites
    within one month of the overpass, as a tree of local positions plus the rows."""
    import zipfile

    from ..data.download import download

    path = data / INFRA_FILE
    if not path.exists() and not online:
        raise ValueError("missing GFW infrastructure file; use --online to fetch it")
    download(INFRA_URL, path, INFRA_BYTES, checksum=("md5", INFRA_MD5))
    with zipfile.ZipFile(path) as z:
        infra = pd.read_csv(z.open("offshore_infrastructure_v20231106.csv"))
    month = pd.Timestamp(instant, unit="s").to_period("M")
    months = {str((month + k).to_timestamp().date()) for k in (-1, 0, 1)}
    near = infra[infra.composite_date.isin(months)].drop_duplicates("structure_id")
    return cKDTree(frame.xy(near.lon.to_numpy(), near.lat.to_numpy())), near.reset_index(drop=True)


def classify(
    det_xy, vessels: pd.DataFrame, geo: Geometry, heard, gate=GATE_M, sign=1.0, structures=None
):
    """Assign detections to apparent AIS positions; return per-detection and per-vessel status."""
    live = vessels[vessels.method != "stale"].reset_index(drop=True)
    stale = vessels[vessels.method == "stale"].reset_index(drop=True)
    true_xy = live[["x", "y"]].to_numpy(dtype=float).reshape(-1, 2)
    if len(live):
        offset, shift = radar_displacement(geo, true_xy, live[["vx", "vy"]].to_numpy(float), sign)
    else:
        offset, shift = np.zeros((0, 2)), np.zeros(0)
    apparent = true_xy + offset
    pairs = assign(apparent, det_xy, gate) if len(live) and len(det_xy) else []
    status = np.full(len(det_xy), "unmatched", dtype=object)
    matched_mmsi = np.zeros(len(det_xy), dtype=np.int64)
    distance = np.full(len(det_xy), np.nan)
    for i, j, d in pairs:
        status[j] = "matched"
        matched_mmsi[j] = live.mmsi[i]
        distance[j] = d
    open_ = status != "matched"
    ok = covered(det_xy, heard)
    near_stale = np.zeros(len(det_xy), dtype=bool)
    if len(stale):
        # A stale vessel could have moved its last speed (20 kn if unknown) times the gap.
        speed = np.nan_to_num(stale.sog_kn.to_numpy(), nan=20) * KNOT_MS
        reach = gate + stale.gap_s.to_numpy() * speed
        sxy = stale[["x", "y"]].to_numpy()
        for k in np.flatnonzero(open_):
            near_stale[k] = bool((np.hypot(*(sxy - det_xy[k]).T) <= reach).any())
    status[open_ & (~ok | near_stale)] = "insufficient"
    if structures is not None and len(det_xy):
        d, _ = structures.query(det_xy, distance_upper_bound=INFRA_RADIUS_M)
        status[open_ & np.isfinite(d)] = "fixed_structure"
    vessel_detected = np.zeros(len(live), dtype=bool)
    vessel_detected[[i for i, _, _ in pairs]] = True
    live = live.assign(
        apparent_x=apparent[:, 0],
        apparent_y=apparent[:, 1],
        displacement_m=shift,
        detected=vessel_detected,
    )
    return status, matched_mmsi, distance, ok, live, stale


def chip_png(vv: np.ndarray, row: int, col: int, half: int = 24) -> str:
    """A small VV chip around the peak, as a base64 PNG (grey, -25 to +5 dB)."""
    from PIL import Image

    h, w = vv.shape
    r0, r1, c0, c1 = max(0, row - half), min(h, row + half), max(0, col - half), min(w, col + half)
    patch = np.nan_to_num(vv[r0:r1, c0:c1], nan=-40)
    grey = np.clip((patch + 25) / 30 * 255, 0, 255).astype("uint8")
    buf = io.BytesIO()
    Image.fromarray(grey).save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


def quicklook(vv: np.ndarray, geo: Geometry, path: Path, size: int = 1400):
    """The window resampled to a regular lon/lat grid for a map overlay; returns its bounds."""
    from PIL import Image

    h, w = vv.shape
    edge = np.r_[0:w:64, w - 1]
    rr = np.concatenate([np.zeros(edge.size), np.full(edge.size, h - 1), edge, edge])
    cc = np.concatenate([edge, edge, np.zeros(edge.size), np.full(edge.size, w - 1)])
    lon, lat = geo.w.lonlat(rr, cc)
    west, east, south, north = lon.min(), lon.max(), lat.min(), lat.max()
    glon, glat = np.meshgrid(np.linspace(west, east, size), np.linspace(north, south, size))
    pix = geo.pixel(geo.frame.xy(glon.ravel(), glat.ravel()))
    r = np.rint(pix[:, 0]).reshape(size, size)
    c = np.rint(pix[:, 1]).reshape(size, size)
    inside = np.isfinite(r) & (r >= 0) & (r < h) & (c >= 0) & (c < w)
    # Average power over 3 x 3 pixels before sampling, to soften speckle at this scale.
    from scipy.ndimage import uniform_filter

    power = uniform_filter(np.nan_to_num(10 ** (vv / 10), nan=0.0), 3)
    db = 10 * np.log10(np.maximum(power, 1e-5))
    grey = np.zeros((size, size), dtype="uint8")
    alpha = np.zeros((size, size), dtype="uint8")
    grey[inside] = np.clip(
        (db[r[inside].astype(int), c[inside].astype(int)] + 25) / 25 * 255, 0, 255
    )
    alpha[inside] = 255
    Image.fromarray(np.dstack([grey, grey, grey, alpha]), "RGBA").save(path, optimize=True)
    return [[float(south), float(west)], [float(north), float(east)]]


RADAR_DB_RANGE = (-25.0, 0.0)


def radar_image(vv: np.ndarray, geo: Geometry, bbox, path: Path, max_side: int = 2048) -> dict:
    """VV backscatter resampled to a regular lon/lat grid over the box, as an RGBA PNG.

    Pixels outside the acquisition are transparent. When the grid is coarser than the native
    10 m, power is averaged over the corresponding block first, so speckle does not alias.
    Returns the Leaflet bounds and the pixel size.
    """
    from PIL import Image
    from scipy.ndimage import uniform_filter

    west, south, east, north = bbox
    km_w = (east - west) * 111.32 * np.cos(np.radians((south + north) / 2))
    km_h = (north - south) * 110.57
    scale = max(km_w, km_h) * 1000 / max_side
    pixel_m = max(10.0, scale)
    width = max(2, int(round(km_w * 1000 / pixel_m)))
    height = max(2, int(round(km_h * 1000 / pixel_m)))
    glon, glat = np.meshgrid(np.linspace(west, east, width), np.linspace(north, south, height))
    pix = geo.pixel(geo.frame.xy(glon.ravel(), glat.ravel()))
    h, w = vv.shape
    r = np.rint(pix[:, 0]).reshape(height, width)
    c = np.rint(pix[:, 1]).reshape(height, width)
    inside = np.isfinite(r) & np.isfinite(c) & (r >= 0) & (r < h) & (c >= 0) & (c < w)
    power = np.nan_to_num(10 ** (vv / 10), nan=0.0)
    block = int(round(pixel_m / 10))
    if block > 1:
        power = uniform_filter(power, block)
    db = 10 * np.log10(np.maximum(power, 1e-5))
    lo, hi = RADAR_DB_RANGE
    ri, ci = r[inside].astype(int), c[inside].astype(int)
    valid = inside.copy()
    valid[inside] = np.isfinite(vv[ri, ci])  # no-data pixels inside the window stay transparent
    grey = np.zeros((height, width), dtype="uint8")
    alpha = np.where(valid, 255, 0).astype("uint8")
    grey[inside] = np.clip((db[ri, ci] - lo) / (hi - lo) * 255, 0, 255)
    Image.fromarray(np.dstack([grey, grey, grey, alpha]), "RGBA").save(path, optimize=True)
    return dict(
        bounds=[[float(south), float(west)], [float(north), float(east)]],
        pixel_m=round(float(pixel_m), 1),
        band="VV",
        db_range=list(RADAR_DB_RANGE),
        size=[width, height],
    )


def run(data: Path, out: Path, online: bool = False) -> dict:
    from .candidates import water_domain
    from .grd_review import GrdWindow, load_pins, scans, with_scores

    pins = load_pins(data)
    frozen_path = data / FROZEN
    if not frozen_path.is_file():
        raise ValueError("run `run.py pilot candidate-grd` first; the frozen v3 ranker is missing")
    frozen = json.loads(frozen_path.read_text())
    window = GrdWindow(data, pins, ALIAS, online)
    geo = Geometry(window)
    scan = scans(data, pins, [ALIAS], online, data / "processed/ml-pilot/v3/grd-scans")[ALIAS]
    cand = with_scores([scan], frozen["priority"])[0].candidates
    field = frozen["recall_field"]
    cand = cand.assign(
        high_recall=cand[field] >= frozen["recall_cut"],
        budget=cand[frozen["budget_field"]] >= frozen["budget_cut"],
    )
    det = cand[cand.high_recall].reset_index(drop=True)
    det_xy = geo.xy(det.row.to_numpy(), det.col.to_numpy())
    det_time = row_times(window, det.row.to_numpy())

    # AIS within a box around the footprint and +-30 minutes of the overpass.
    h, w = window.height, window.width
    corner_lon, corner_lat = window.lonlat(np.r_[0, 0, h - 1, h - 1], np.r_[0, w - 1, 0, w - 1])
    bbox = (
        corner_lon.min() - 0.15,
        corner_lat.min() - 0.1,
        corner_lon.max() + 0.15,
        corner_lat.max() + 0.1,
    )
    times = row_times(window, np.array([0, h - 1]))
    t_mid = float(times.mean())
    cache = out / "ais.parquet"
    ais = read_ais(data, bbox, t_mid - HALF_WINDOW_S, t_mid + HALF_WINDOW_S)
    ais.to_parquet(cache, index=False)

    def when(xy):
        p = geo.pixel(np.asarray(xy)[None, :])[0]
        row = p[0] if np.isfinite(p[0]) else h / 2
        return row_times(window, np.array([np.clip(row, 0, h - 1)]))[0]

    vessels = track_positions(ais, geo.frame, when)
    pix = geo.pixel(vessels[["x", "y"]].to_numpy())
    inside = np.isfinite(pix[:, 0]) & (pix[:, 0] >= 0) & (pix[:, 0] < h)
    inside &= np.isfinite(pix[:, 1]) & (pix[:, 1] >= 0) & (pix[:, 1] < w)
    vessels = vessels.assign(in_window=inside, row=pix[:, 0], col=pix[:, 1])
    vessels = vessels[vessels.in_window].reset_index(drop=True)
    heard = reception(ais, geo.frame)
    structures, infra = fixed_structures(data, t_mid, geo.frame, online)
    infra = infra[
        [bool(np.isfinite(v)) for v in geo.pixel(geo.frame.xy(infra.lon, infra.lat))[:, 0]]
    ]
    cover, fallback = window.water()
    _, search = water_domain(cover, fallback)
    r = np.clip(np.rint(vessels.row.to_numpy()).astype(int), 0, h - 1)
    c = np.clip(np.rint(vessels.col.to_numpy()).astype(int), 0, w - 1)
    vessels = vessels.assign(in_search=search[r, c])

    # Physics check on reviewed vessels: is the along-flight displacement as predicted?
    labels = scan.labels
    vessel_labels = labels[labels.target == "vessel"]
    lab_xy = geo.xy(vessel_labels.row.to_numpy(), vessel_labels.col.to_numpy())
    checks: dict[str, Any] = doppler_check(lab_xy, vessels, geo)
    # The physics fixes the sign. Flip it only if the opposite sign fits moving vessels better.
    m = checks.get("median_abs_along_track_m", {})
    flip = (
        m.get("moving_opposite_sign") is not None
        and m["moving_opposite_sign"] < m["moving_corrected"]
    )
    sign = -1.0 if flip else 1.0
    checks["sign_used"] = sign

    status, matched, distance, ok, live, stale = classify(
        det_xy, vessels, geo, heard, GATE_M, sign, structures
    )
    # Why AIS vessels went undetected: outside the searched water, no permissive peak within
    # the gate of their apparent position, or a peak below the high-recall cutoff.
    pool_xy = geo.xy(cand.row.to_numpy(), cand.col.to_numpy())
    near_peak = (
        np.isfinite(
            cKDTree(pool_xy).query(
                live[["apparent_x", "apparent_y"]].to_numpy(), distance_upper_bound=GATE_M
            )[0]
        )
        if len(live)
        else np.zeros(0, dtype=bool)
    )
    reason = np.where(
        live.detected,
        "detected",
        np.where(
            ~live.in_search,
            "outside searched water",
            np.where(near_peak, "below queue cutoff", "no radar peak"),
        ),
    )
    live = live.assign(undetected_reason=reason)
    det = det.assign(
        status=status,
        matched_mmsi=matched,
        match_distance_m=distance,
        reception_demonstrated=ok,
        acquired_utc=[
            datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] for t in det_time
        ],
    )

    # The matcher on reviewed labels as perfect detections, against xView3's own AIS correlation.
    reviewed = labels[labels.target.isin(["vessel", "non_vessel"])].reset_index(drop=True)
    rev_xy = geo.xy(reviewed.row.to_numpy(), reviewed.col.to_numpy())
    rstatus, *_ = classify(rev_xy, vessels, geo, heard, GATE_M, sign, structures)
    reviewed = reviewed.assign(status=rstatus)
    agreement = (
        reviewed.groupby(["target", "annotation_source", "status"]).size().unstack(fill_value=0)
    )
    gates = {}
    for g in (100.0, 200.0, 300.0, 500.0):
        s_g, *_ = classify(rev_xy, vessels, geo, heard, g, sign, structures)
        v = reviewed.target.eq("vessel").to_numpy()
        a = reviewed.annotation_source.eq("ais/manual").to_numpy()
        gates[str(int(g))] = dict(
            ais_correlated_vessels_matched=int(((s_g == "matched") & v & a).sum()),
            ais_correlated_vessels=int((v & a).sum()),
            manual_only_vessels_matched=int(((s_g == "matched") & v & ~a).sum()),
            manual_only_vessels=int((v & ~a).sum()),
        )

    vv, _ = window.sigma0()
    summary = make_summary(
        det, live, stale, vessels, scan, frozen, frozen_path, checks, agreement, gates
    )
    write_json(out / "summary.json", summary)
    summary["fixed_structures"] = dict(
        source="GFW offshore infrastructure v20231106 (Paolo et al. 2024, CC BY 4.0)",
        composites_within_one_month=int(len(infra)),
        radius_m=INFRA_RADIUS_M,
    )
    write_json(out / "summary.json", summary)
    payload = map_payload(det, live, stale, vv, geo, frozen, frozen_path, window, summary)
    payload["structures"] = [
        dict(lon=float(a), lat=float(b), label=c)
        for a, b, c in zip(infra.lon, infra.lat, infra.label, strict=True)
    ]
    bounds = quicklook(vv, geo, out / "radar.png")
    write_map(out / "index.html", payload, bounds)
    det.drop(columns=[c for c in det.columns if c.startswith("_")]).to_parquet(
        out / "detections.parquet", index=False
    )
    live.to_parquet(out / "ais_at_overpass.parquet", index=False)
    return summary


def make_summary(det, live, stale, vessels, scan, frozen, frozen_path, checks, agreement, gates):
    budget = det[det.budget]

    def counts(frame):
        return {k: int(v) for k, v in frame.status.value_counts().items()}

    return dict(
        scene=scan.scene.id,
        window=scan.scene.alias,
        acquisition_utc=[scan.scene.time.start.isoformat(), scan.scene.time.end.isoformat()],
        searched_water_km2=scan.area,
        model=dict(name=frozen["model"], sha256=file_hash(frozen_path)),
        gate_m=GATE_M,
        detections=dict(
            high_recall_queue=dict(total=len(det), **counts(det)),
            budget_queue=dict(total=len(budget), **counts(budget)),
        ),
        ais=dict(
            vessels_reporting_in_window=int(len(vessels)),
            positioned_at_overpass=int(len(live)),
            stale=int(len(stale)),
            methods={k: int(v) for k, v in live.method.value_counts().items()},
            in_searched_water=int(live.in_search.sum()),
            detected_by_high_recall_queue=int(live.detected.sum()),
            undetected_reasons={
                k: int(v) for k, v in live.undetected_reason.value_counts().items()
            },
            displacement_m=dict(
                median_abs=float(np.median(np.abs(live.displacement_m))) if len(live) else None,
                max_abs=float(np.max(np.abs(live.displacement_m))) if len(live) else None,
            ),
        ),
        doppler_check=checks,
        reviewed_label_matching={
            "rows": [f"{a}|{b}" for a, b in agreement.index],
            "columns": list(agreement.columns),
            "counts": agreement.to_numpy().tolist(),
        },
        reviewed_vessel_matching_by_gate=gates,
        caution=(
            "Unmatched means no AIS position within the gate after interpolation and motion "
            "correction, where AIS reception is demonstrated. It is not evidence of illegal "
            "activity, nationality or deliberate AIS disablement."
        ),
    )


def map_payload(det, live, stale, vv, geo, frozen, frozen_path, window, summary) -> dict:
    lon, lat = window.lonlat(det.row.to_numpy(), det.col.to_numpy())
    rank = det[frozen["recall_field"]].rank(ascending=False, method="first").astype(int)
    detections = [
        dict(
            id=r.candidate_id,
            lon=float(lon[k]),
            lat=float(lat[k]),
            status=r.status,
            queue="budget" if r.budget else "high_recall",
            score=round(float(getattr(r, frozen["recall_field"])), 3),
            rank=int(rank.iloc[k]),
            contrast=round(float(r.score), 1),
            acquired=r.acquired_utc,
            mmsi=int(r.matched_mmsi) or None,
            distance_m=(
                None if not np.isfinite(r.match_distance_m) else round(float(r.match_distance_m))
            ),
            reception=bool(r.reception_demonstrated),
            chip=chip_png(vv, int(r.row), int(r.col)),
        )
        for k, r in enumerate(det.itertuples(index=False))
    ]
    inv = 180 / np.pi / EARTH_RADIUS_M

    def lonlat(x, y):
        return (
            geo.frame.lon0 + x * inv / np.cos(np.radians(geo.frame.lat0)),
            geo.frame.lat0 + y * inv,
        )

    ais = []
    for v in pd.concat([live.assign(state="positioned"), stale.assign(state="stale")]).itertuples():
        lo, la = lonlat(v.x, v.y)
        entry = dict(
            mmsi=int(v.mmsi),
            name=v.name,
            type=v.ship_type,
            transponder=v.transponder,
            length_m=None if not np.isfinite(v.length_m) else float(v.length_m),
            sog_kn=None if not np.isfinite(v.sog_kn) else float(v.sog_kn),
            cog_deg=None if not np.isfinite(v.cog_deg) else float(v.cog_deg),
            method=v.method,
            gap_s=round(float(v.gap_s)),
            lon=float(lo),
            lat=float(la),
            state=v.state,
        )
        if v.state == "positioned":
            alo, ala = lonlat(v.apparent_x, v.apparent_y)
            entry.update(
                apparent_lon=float(alo),
                apparent_lat=float(ala),
                displacement_m=round(float(v.displacement_m)),
                detected=bool(v.detected),
                reason=v.undetected_reason,
            )
        ais.append(entry)
    return dict(
        detections=detections,
        ais=ais,
        summary=summary,
        model=f"{frozen['model']} (frozen; sha256 {file_hash(frozen_path)[:12]})",
        computed=f"computed offline {datetime.now(UTC).date().isoformat()} from pinned inputs",
    )


def write_map(path: Path, payload: dict, bounds) -> None:
    template = Path(__file__).with_name("reveal_map.html").read_text(encoding="utf-8")
    html = template.replace("__PAYLOAD__", json.dumps(payload, allow_nan=False))
    html = html.replace("__BOUNDS__", json.dumps(bounds))
    path.write_text(html, encoding="utf-8")
