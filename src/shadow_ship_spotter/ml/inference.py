"""Inference for the application: one Sentinel-1 GRD product and one WGS84 box in, GeoJSON out.

``detect`` resolves the exact Planetary Computer product and finds the native window covering
the box through the product's control points, corrected for terrain and the geoid. It then:

1. fetches and calibrates that window;
2. runs the coastal peak search and a frozen ranker (v3, or the chip CNN on top of v3);
3. optionally matches AIS from any provider, and GFW's published predictions where the local
   South China Sea extract has the scene;
4. returns a GeoJSON FeatureCollection, the contract for the map application
   (``docs/inference.md``).

Nothing here is tuned per call. Every cutoff comes from the frozen model, and every window keeps
a receipt with file digests.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
import pandas as pd
import rasterio
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import cKDTree
from shapely.geometry import box, mapping, shape

from ..data.catalog import COLLECTION, STAC, pc_asset
from ..data.contracts import sensing_interval
from ..data.download import file_hash
from ..data.http import get_json
from ..data.storage import write_json
from . import grd, reveal
from .candidates import scan_grid

INFER_ROOT = "raw/pc-grd-inference"
GRD_PINS = "splits/candidate-grd-inputs.json"
# The chip ranker beat v3 on validation (and on held-out tests with no selection); v3 remains
# the fallback when the chip run has not been made in this checkout.
DEFAULT_MODELS = (
    "processed/ml-pilot/v3/chip-ranker/frozen-chip.json",
    "processed/ml-pilot/v3/candidate-grd/frozen-v3_many_acquisitions.json",
)
GFW_SCS = "processed/gfw_sar_detections_scs.parquet"
MAX_SIDE = 8192
MARGIN = 64
SCHEMA = "sss-detections/1"
CAUTION = (
    "Unmatched means no AIS position within the gate after interpolation and motion "
    "correction, where AIS reception is demonstrated. It is not evidence of illegal activity, "
    "nationality or deliberate AIS disablement. Without an AIS source every detection is "
    "'insufficient AIS information'."
)
CELL_CAUTION = (
    "AIS compared at cell level with GFW hourly presence: unmatched means no AIS presence in or "
    "beside the detection's 0.01-degree cell in the overpass hour, where AIS was heard within "
    "20 km; matched means some AIS vessel was in that cell, not necessarily this one. It is not "
    "evidence of illegal activity, nationality or deliberate AIS disablement."
)


@dataclass
class Product:
    item_id: str
    parent: str
    width: int
    height: int
    gcps: list[list[float]]
    footprint: Any  # shapely geometry


def resolve(data: Path, scene: str, online: bool) -> Product:
    """The exact GRD product, its size, footprint and control points (cached for offline use)."""
    item_id = scene if scene.count("_") == 7 else scene.rsplit("_", 1)[0]
    cache = data / INFER_ROOT / item_id / "product.json"
    if cache.is_file():
        p = json.loads(cache.read_text())
    else:
        if not online:
            raise ValueError(f"product {item_id} not cached; use --online to resolve it")
        item = get_json(f"{STAC}/collections/{COLLECTION}/items/{item_id}")
        parent = pc_asset(item, "vv")[0]
        token = get_json(f"https://planetarycomputer.microsoft.com/api/sas/v1/token/{COLLECTION}")[
            "token"
        ].lstrip("?")
        with rasterio.Env(
            AZURE_STORAGE_ACCOUNT="sentinel1euwest",
            AZURE_STORAGE_SAS_TOKEN=token,
            GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        ):
            with rasterio.open("/vsiaz" + urlparse(pc_asset(item, "vv")[1]).path) as src:
                gcps, crs = src.gcps
                if not gcps or str(crs) != "EPSG:4326":
                    raise ValueError("expected WGS84 control points in the GRD product")
                points = [[g.row, g.col, g.x, g.y, g.z] for g in gcps]
        p = dict(
            item_id=item_id,
            parent=parent,
            shape=item["properties"]["s1:shape"],
            geometry=item["geometry"],
            gcps=points,
            retrieved_at=datetime.now(UTC).isoformat(),
        )
        write_json(cache, p)
    if scene.count("_") == 8 and p["parent"] != scene:
        raise ValueError(f"Planetary Computer serves {p['parent']}, not {scene}")
    width, height = p["shape"]
    return Product(item_id, p["parent"], width, height, p["gcps"], shape(p["geometry"]))


def plan_window(product: Product, geoid, bbox) -> tuple[list[int] | None, float]:
    """Native window covering the box (plus a margin), and the box fraction inside the footprint."""
    west, south, east, north = bbox
    aoi = box(west, south, east, north)
    coverage = float(product.footprint.intersection(aoi).area / aoi.area)
    if coverage == 0:
        return None, 0.0
    geo = grd.Geolocation(product.gcps, geoid=geoid)
    rr, cc = np.meshgrid(
        np.r_[0 : product.height : 128, product.height - 1],
        np.r_[0 : product.width : 128, product.width - 1],
        indexing="ij",
    )
    lon, lat = geo(rr.ravel(), cc.ravel())
    inverse = LinearNDInterpolator(
        np.column_stack([lon, lat]), np.column_stack([rr.ravel(), cc.ravel()])
    )
    glon, glat = np.meshgrid(np.linspace(west, east, 40), np.linspace(south, north, 40))
    pix = inverse(np.column_stack([glon.ravel(), glat.ravel()]))
    pix = pix[np.isfinite(pix).all(axis=1)]
    if not len(pix):
        return None, coverage
    r0 = max(0, int(np.floor(pix[:, 0].min())) - MARGIN)
    r1 = min(product.height, int(np.ceil(pix[:, 0].max())) + MARGIN)
    c0 = max(0, int(np.floor(pix[:, 1].min())) - MARGIN)
    c1 = min(product.width, int(np.ceil(pix[:, 1].max())) + MARGIN)
    if r1 - r0 > MAX_SIDE or c1 - c0 > MAX_SIDE:
        raise ValueError(
            f"box needs a {c1 - c0} x {r1 - r0} pixel window; split it into areas "
            f"of at most {MAX_SIDE} pixels (about {MAX_SIDE // 100} km) per side"
        )
    return [c0, r0, c1 - c0, r1 - r0], coverage


def tile_pins(data: Path, tiles: list[str], pinned: dict, online: bool) -> dict:
    """WorldCover tile records: the pinned ones, else the publisher's listing (online)."""
    out = {}
    for t in tiles:
        if t in pinned:
            out[t] = pinned[t]
            continue
        local = data / "raw/worldcover-2020-v100" / f"ESA_WorldCover_10m_2020_v100_{t}_Map.tif"
        if local.exists():
            out[t] = dict(file=local.name, size=local.stat().st_size)
        elif online:
            out[t] = grd.worldcover_listing(t)
        else:
            raise ValueError(f"WorldCover tile {t} is not local; use --online")
    return out


def load_ais(path: Path) -> pd.DataFrame:
    """Provider-neutral AIS positions: mmsi, t (UTC epoch s) or time (ISO 8601), lon, lat, and
    optionally sog_kn, cog_deg, name, ship_type, transponder, length_m."""
    ais = pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)
    if "t" not in ais and "time" in ais:
        ais["t"] = pd.to_datetime(ais.time, utc=True).astype("int64") / 1e9
    missing = {"mmsi", "t", "lon", "lat"} - set(ais.columns)
    if missing:
        raise ValueError(f"AIS file lacks {sorted(missing)}")
    defaults = dict(
        sog_kn=np.nan, cog_deg=np.nan, name="", ship_type="", transponder="", length_m=np.nan
    )
    for k, v in defaults.items():
        if k not in ais:
            ais[k] = v
    return ais.sort_values(["mmsi", "t"]).reset_index(drop=True)


def score(candidates: pd.DataFrame, model_path: Path, data: Path, layers):
    """Ranking fields and queue flags from a frozen model (v3 trees, or chip CNN over v3)."""
    from .candidate_priority import scores

    frozen = json.loads(model_path.read_text())
    c = candidates.copy()
    if frozen.get("model") == "chip_cnn_v1":
        import torch

        from .chip_ranker import blend_fields, chips, cnn_logits, network

        v3 = json.loads((data / frozen["v3"]["path"]).read_text())
        if file_hash(data / frozen["v3"]["path"]) != frozen["v3"]["sha256"]:
            raise ValueError("the v3 ranker under the chip model has changed")
        c["review_score"] = scores(c, v3["priority"]) if len(c) else []
        kept = np.flatnonzero(c.review_score.to_numpy() >= frozen["prefilter"]["cut"])
        weights = model_path.parent / frozen["weights"]["file"]
        if file_hash(weights) != frozen["weights"]["sha256"]:
            raise ValueError("chip CNN weights differ from the frozen model")
        net = network()
        net.load_state_dict(torch.load(weights, weights_only=True, map_location="cpu"))
        bands, water = layers()
        logits = cnn_logits(
            net, chips(bands, water, c.row.to_numpy()[kept], c.col.to_numpy()[kept])
        )
        c = blend_fields(c, logits, kept)
    else:
        c["review_score"] = scores(c, frozen["priority"]) if len(c) else []
    c["high_recall"] = c[frozen["recall_field"]] >= frozen["recall_cut"]
    c["budget"] = c[frozen["budget_field"]] >= frozen["budget_cut"]
    c["rank_score"] = c[frozen["recall_field"]]
    return c, frozen


def detect(
    data: Path,
    scene: str,
    bbox: tuple[float, float, float, float],
    model: Path | None = None,
    ais: Path | None = None,
    online: bool = False,
    with_chips: bool = True,
    progress=None,
    radar_png: Path | None = None,
    presence: list[dict] | None = None,
) -> dict:
    """``progress(stage)`` is called at each stage, for interfaces that report status.

    With ``radar_png``, the box's VV radar image is written there as a georeferenced PNG and
    ``metadata.radar_overlay`` gives its bounds.

    With ``presence`` (GFW hourly AIS presence cells, see ``data.gfw.presence``) and no
    position-level ``ais``, detections are compared with AIS at cell level (``cell_status``)."""
    from .grd_review import GrdWindow

    def stage(name: str) -> None:
        if progress is not None:
            progress(name)

    stage("resolving product")
    if model is None:
        found = [data / m for m in DEFAULT_MODELS if (data / m).is_file()]
        if not found:
            raise ValueError("no frozen ranker: run `run.py pilot chip-ranker` or `candidate-grd`")
        model = found[0]
    model_path = model
    product = resolve(data, scene, online)
    pins = json.loads((data / GRD_PINS).read_text())
    geoid = grd.Geoid(grd.geoid_grid(data, pins.get("geoid"), online))
    interval = sensing_interval(product.parent)
    stage("planning window")
    window, coverage = plan_window(product, geoid, bbox)
    meta: dict[str, Any] = dict(
        schema=SCHEMA,
        scene=product.parent,
        acquisition_utc=[interval.start.isoformat(), interval.end.isoformat()],
        aoi=list(bbox),
        aoi_coverage_fraction=round(coverage, 4),
        footprint=mapping(product.footprint),
        generated_utc=datetime.now(UTC).isoformat(timespec="seconds"),
        caution=CAUTION,
    )
    if window is None:
        meta.update(state="no_imagery", counts={})
        return dict(type="FeatureCollection", features=[], metadata=meta)

    col0, row0, w, h = window
    geo_full = grd.Geolocation(product.gcps, geoid=geoid)
    edge_r = np.r_[0:h:256, h - 1]
    edge_c = np.r_[0:w:256, w - 1]
    rr = np.concatenate([np.zeros(edge_c.size), np.full(edge_c.size, h - 1), edge_r, edge_r]) + row0
    cc = np.concatenate([edge_c, edge_c, np.zeros(edge_r.size), np.full(edge_r.size, w - 1)]) + col0
    tiles = grd.tiles_for(*geo_full(rr, cc))
    alias = f"{product.item_id}_{col0}_{row0}_{w}_{h}"
    wpins = dict(
        windows={alias: dict(parent=product.parent, role="inference", window=window, tiles=tiles)},
        tiles=tile_pins(data, tiles, pins["tiles"], online),
        geoid=pins.get("geoid"),
    )
    stage("fetching radar window")
    win = GrdWindow(data, wpins, alias, online, root=INFER_ROOT)
    stage("calibrating and masking water")
    vv, vh = win.sigma0()
    cover, fallback = win.water()
    labels = pd.DataFrame(
        columns=["review_id", "row", "col", "target", "annotation_source", "shore_km", "domain"]
    ).astype({"row": int, "col": int})
    labels["owi"], labels["worldcover"] = pd.Series(dtype=int), pd.Series(dtype=int)
    stage("searching radar peaks")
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

    def layers():
        from .candidates import water_domain

        return np.stack([vv, vh]), water_domain(cover, fallback)[1]

    stage("scoring candidates")
    cand, frozen = score(scan.candidates, model_path, data, layers)
    west, south, east, north = bbox
    inside = cand.lon.between(west, east) & cand.lat.between(south, north)
    det = cand[cand.high_recall & inside].reset_index(drop=True)
    det["imaged_utc"] = [
        datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        for t in reveal.row_times(win, det.row.to_numpy())
    ]
    det["rank"] = det.rank_score.rank(ascending=False, method="first").astype(int)

    geo = reveal.Geometry(win)
    det_xy = geo.xy(det.row.to_numpy(), det.col.to_numpy())
    features: list[dict] = []
    t_mid = float(reveal.row_times(win, np.array([h // 2]))[0])
    structures = None
    year = interval.start.year
    # GFW's infrastructure composites span 2017-2021; later scenes get no structure layer.
    if 2017 <= year <= 2021 and ((data / reveal.INFRA_FILE).exists() or online):
        tree, rows = reveal.fixed_structures(data, t_mid, geo.frame, online)
        structures = tree if len(rows) else None
    det["status"], det["ais_mmsi"], det["ais_distance_m"] = "insufficient", 0, np.nan
    det["status_reason"] = "no AIS source supplied"
    ais_meta: dict[str, Any] | None = None
    if ais is not None:
        stage("matching AIS")
        positions = load_ais(ais)
        positions = positions[
            positions.lon.between(west - 0.2, east + 0.2)
            & positions.lat.between(south - 0.2, north + 0.2)
            & positions.t.between(t_mid - reveal.HALF_WINDOW_S, t_mid + reveal.HALF_WINDOW_S)
        ]

        def when(xy):
            p = geo.pixel(np.asarray(xy)[None, :])[0]
            row = p[0] if np.isfinite(p[0]) else h / 2
            return reveal.row_times(win, np.array([np.clip(row, 0, h - 1)]))[0]

        vessels = reveal.track_positions(positions, geo.frame, when)
        if len(vessels):
            pix = geo.pixel(vessels[["x", "y"]].to_numpy())
            ok = np.isfinite(pix).all(axis=1)
            vessels = vessels[ok].reset_index(drop=True)
        heard = reveal.reception(positions, geo.frame) if len(positions) else None
        status, mmsi, dist, _, live, stale = reveal.classify(
            det_xy, vessels, geo, heard, reveal.GATE_M, 1.0, structures
        )
        det["status"], det["ais_mmsi"], det["ais_distance_m"] = status, mmsi, dist
        det["status_reason"] = pd.Series(status).map(
            dict(
                matched="AIS position within the gate",
                unmatched="no AIS position within the gate; reception demonstrated nearby",
                insufficient=(
                    "AIS reception not demonstrated nearby, or a stale vessel could be here"
                ),
                fixed_structure="within 150 m of GFW-mapped offshore infrastructure",
            )
        )
        inv = 180 / np.pi / reveal.EARTH_RADIUS_M
        for v in pd.concat(
            [live.assign(state="positioned"), stale.assign(state="stale")]
        ).itertuples():
            lon = geo.frame.lon0 + v.x * inv / np.cos(np.radians(geo.frame.lat0))
            lat = geo.frame.lat0 + v.y * inv
            if not (west <= lon <= east and south <= lat <= north):
                continue
            features.append(
                dict(
                    type="Feature",
                    geometry=dict(type="Point", coordinates=[round(lon, 6), round(lat, 6)]),
                    properties=dict(
                        kind="ais_vessel",
                        mmsi=int(v.mmsi),
                        name=v.name or None,
                        ship_type=v.ship_type or None,
                        sog_kn=None if not np.isfinite(v.sog_kn) else float(v.sog_kn),
                        cog_deg=None if not np.isfinite(v.cog_deg) else float(v.cog_deg),
                        position=v.method,
                        report_gap_s=round(float(v.gap_s)),
                        detected=bool(getattr(v, "detected", False)),
                    ),
                )
            )
        receipt = ais.with_suffix(".json")
        ais_meta = dict(
            source=str(ais.name),
            provenance=json.loads(receipt.read_text()) if receipt.exists() else None,
            sha256=file_hash(ais),
            reports=int(len(positions)),
            vessels_positioned=int(len(live)),
            vessels_stale=int(len(stale)),
            gate_m=reveal.GATE_M,
        )
    elif presence is not None:
        stage("comparing with AIS presence")
        status, reason, near_m, kept = cell_status(det_xy, presence, geo, t_mid, structures)
        det["status"], det["status_reason"], det["ais_distance_m"] = status, reason, near_m
        det["match_level"] = "cell"
        ais_meta = dict(
            source="Global Fishing Watch AIS presence (hourly, 0.01 degree; satellite and "
            "terrestrial AIS)",
            level="cell",
            cells_in_area=sum(west <= lo <= east and south <= la <= north for lo, la in kept),
            cells_with_margin=len(kept),
            match_radius_m=round(cell_match_m(geo.frame.lat0)),
            reception_radius_m=CELL_RECEPTION_M,
        )
    elif structures is not None and len(det_xy):
        d, _ = structures.query(det_xy, distance_upper_bound=reveal.INFRA_RADIUS_M)
        det.loc[np.isfinite(d), "status"] = "fixed_structure"
        det.loc[np.isfinite(d), "status_reason"] = (
            "within 150 m of GFW-mapped offshore infrastructure"
        )

    # GFW's published predictions for the same scene, where the local SCS extract has them.
    reference = None
    if (data / GFW_SCS).exists():
        gfw = pd.read_parquet(data / GFW_SCS)
        gfw = gfw[
            (gfw.scene_id == product.parent)
            & gfw.lon.between(west, east)
            & gfw.lat.between(south, north)
        ]
        if len(gfw):
            gxy = geo.frame.xy(gfw.lon.to_numpy(), gfw.lat.to_numpy())
            near = (
                cKDTree(det_xy).query(gxy, distance_upper_bound=200)[0]
                if len(det_xy)
                else np.full(len(gfw), np.inf)
            )
            reference = dict(
                source=(
                    "GFW SAR vessel detections 2017-2021 (Paolo et al. 2024), "
                    "matched to AIS by GFW"
                ),
                predictions=int(len(gfw)),
                with_our_detection_within_200m=int(np.isfinite(near).sum()),
                by_category={k: int(v) for k, v in gfw.matched_category.value_counts().items()},
            )
            for (lon, lat, cat, length), hit in zip(
                gfw[["lon", "lat", "matched_category", "length_m"]].itertuples(index=False),
                np.isfinite(near),
                strict=True,
            ):
                features.append(
                    dict(
                        type="Feature",
                        geometry=dict(
                            type="Point", coordinates=[round(float(lon), 6), round(float(lat), 6)]
                        ),
                        properties=dict(
                            kind="gfw_prediction",
                            gfw_category=cat,
                            gfw_length_m=None if not np.isfinite(length) else float(length),
                            our_detection_within_200m=bool(hit),
                        ),
                    )
                )

    det["shore_m"] = shore_distance(cover, det.row.to_numpy(), det.col.to_numpy())

    stage("writing results")
    radar_overlay = None
    if radar_png is not None:
        radar_png.parent.mkdir(parents=True, exist_ok=True)
        radar_overlay = reveal.radar_image(vv, geo, bbox, radar_png)
    for r in det.itertuples(index=False):
        props = dict(
            kind="detection",
            id=r.candidate_id,
            queue="budget" if r.budget else "high_recall",
            rank=int(r.rank),
            score=round(float(r.rank_score), 3),
            radar_contrast=round(float(r.score), 2),
            imaged_utc=r.imaged_utc,
            status=r.status,
            status_reason=r.status_reason,
            ais_mmsi=int(r.ais_mmsi) or None,
            ais_distance_m=(
                None if not np.isfinite(r.ais_distance_m) else round(float(r.ais_distance_m))
            ),
            match_level=getattr(r, "match_level", "position" if ais is not None else None),
            shore_m=None if not np.isfinite(r.shore_m) else round(float(r.shore_m)),
        )
        if with_chips:
            props["chip_png_base64"] = reveal.chip_png(vv, int(r.row), int(r.col))
        features.append(
            dict(
                type="Feature",
                geometry=dict(
                    type="Point", coordinates=[round(float(r.lon), 6), round(float(r.lat), 6)]
                ),
                properties=props,
            )
        )
    counts: dict[str, int] = {
        "detections": int(len(det)),
        "budget_queue": int(det.budget.sum()),
        **{f"status_{k}": int(v) for k, v in det.status.value_counts().items()},
    }
    if ais_meta and "vessels_positioned" in ais_meta:
        counts["ais_vessels"] = int(ais_meta["vessels_positioned"])
    meta.update(
        caution=CELL_CAUTION if presence is not None and ais is None else CAUTION,
        state="complete" if coverage >= 0.999 else "partial_coverage",
        window=window,
        searched_water_km2_in_window=round(scan.area, 2),
        model=dict(
            name=frozen.get("model", model_path.stem),
            file=(
                str(model_path.relative_to(data))
                if model_path.is_relative_to(data)
                else str(model_path)
            ),
            sha256=file_hash(model_path),
            recall_queue=dict(field=frozen["recall_field"], cut=frozen["recall_cut"]),
            budget_queue=dict(field=frozen["budget_field"], cut=frozen["budget_cut"]),
        ),
        inputs=dict(
            window_files={k: v["sha256"] for k, v in win.receipt["files"].items()},
            worldcover_tiles=sorted(wpins["tiles"]),
            geoid=pins.get("geoid", {}).get("sha256"),
            gfw_infrastructure=structures is not None,
        ),
        ais=ais_meta,
        gfw_reference=reference,
        counts=counts,
        radar_overlay=radar_overlay,
    )
    return dict(type="FeatureCollection", features=features, metadata=meta)


SHORE_MAX_PX = 50  # look for land up to 500 m away
GRD_PIXEL_M = 10.0  # IW GRDH pixel spacing


def shore_distance(cover: np.ndarray, rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """Metres from each detection to the nearest WorldCover land pixel on the radar grid, or
    NaN when there is none within 500 m (classes 0, no data, and 80, water, are not land)."""
    out = np.full(len(rows), np.nan)
    land = (cover != 0) & (cover != 80)
    if not land.any():
        return out
    h, w = land.shape
    for i, (r, c) in enumerate(zip(rows, cols, strict=True)):
        r0, r1 = max(0, r - SHORE_MAX_PX), min(h, r + SHORE_MAX_PX + 1)
        c0, c1 = max(0, c - SHORE_MAX_PX), min(w, c + SHORE_MAX_PX + 1)
        yy, xx = np.nonzero(land[r0:r1, c0:c1])
        if len(yy):
            d = np.hypot(yy + r0 - r, xx + c0 - c).min() * GRD_PIXEL_M
            if d <= SHORE_MAX_PX * GRD_PIXEL_M:
                out[i] = d
    return out


CELL_DEG = 0.01  # GFW presence grid
CELL_MARGIN_M = 350.0  # beyond the cell's half diagonal: geolocation and azimuth displacement
CELL_RECEPTION_M = 20_000.0


def cell_match_m(lat: float) -> float:
    """Detection-to-cell-centre radius: the 0.01-degree cell's half diagonal plus a margin
    (about 990 m at 55.5 N, 1,120 m at 18 N)."""
    k = np.pi / 180 * reveal.EARTH_RADIUS_M * CELL_DEG
    return float(0.5 * np.hypot(k, k * np.cos(np.radians(lat))) + CELL_MARGIN_M)


def cell_status(
    det_xy,
    presence: list[dict],
    geo,
    t_mid: float,
    structures=None,
    window_s: float = 0.0,
    match_m: float | None = None,
    reception_m: float = CELL_RECEPTION_M,
):
    """Compare detections with GFW hourly AIS presence cells at the overpass.

    Cells of the hour containing the overpass are kept (``window_s`` widens this). A detection
    within ``cell_match_m`` of a kept cell centre is ``matched`` at cell level: some
    AIS-transmitting vessel was in that cell that hour, not necessarily this one. With no cell
    that close but some within 20 km, reception is demonstrated and the detection is
    ``unmatched``; with none within 20 km it is ``insufficient``. Unmatched detections beside
    mapped infrastructure become ``fixed_structure``.

    Checked against position-level matching with Danish AIS (North Sea, 2020-09-28, 196
    detections): 63 of 65 position-matched detections were cell-matched, and 94 of 96
    cell-unmatched detections were position-unmatched. Cell level is conservative: it rarely
    calls an AIS vessel dark, but it calls 36 of 122 position-unmatched detections matched
    because another vessel was in the same cell that hour.
    """
    if match_m is None:
        match_m = cell_match_m(geo.frame.lat0)
    kept = []
    for f in presence:
        hour = f["properties"].get("hour_utc")
        if not hour:
            continue
        start = datetime.strptime(hour, "%Y-%m-%d %H:%M").replace(tzinfo=UTC).timestamp()
        if start <= t_mid + window_s and start + 3600 > t_mid - window_s:
            kept.append(f["geometry"]["coordinates"])
    n = len(det_xy)
    status = np.full(n, "insufficient", dtype=object)
    reason = np.full(n, "no AIS presence within 20 km within an hour of the overpass", dtype=object)
    near_m = np.full(n, np.nan)
    if kept and n:
        cells = geo.frame.xy(*np.array(kept).T)
        d, _ = cKDTree(cells).query(det_xy)
        matched = d <= match_m
        received = d <= reception_m
        status[received] = "unmatched"
        reason[received] = (
            f"no AIS presence within {match_m:.0f} m that hour; AIS presence within 20 km"
        )
        status[matched] = "matched"
        reason[matched] = (
            "AIS presence in this 0.01° cell that hour (cell level: some AIS vessel, "
            "not necessarily this one)"
        )
        near_m = np.where(received, d, np.nan)
    if structures is not None and n:
        d, _ = structures.query(det_xy, distance_upper_bound=reveal.INFRA_RADIUS_M)
        flag = np.isfinite(d) & (status != "matched")
        status[flag] = "fixed_structure"
        reason[flag] = "within 150 m of GFW-mapped offshore infrastructure"
    return status, reason, near_m, kept


def write(result: dict, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    tmp.replace(dest)
    return dest


def default_output(data: Path, scene: str, bbox) -> Path:
    item = scene if scene.count("_") == 7 else scene.rsplit("_", 1)[0]
    key = hashlib.sha256(json.dumps([item, [float(v) for v in bbox]]).encode()).hexdigest()[:10]
    return data / "processed/detections" / f"{item}_{key}.geojson"
