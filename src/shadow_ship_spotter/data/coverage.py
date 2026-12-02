"""Where Sentinel-1 looks, before a zone is drawn: acquisition days per grid cell and footprints.

One Planetary Computer catalogue search over the map view and a date range; footprints are
rasterised per day so each cell counts the distinct days it was imaged.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta
from urllib.parse import urlencode

import numpy as np
from rasterio.features import rasterize
from rasterio.transform import from_bounds
from shapely.geometry import box, mapping, shape

from .catalog import COLLECTION, STAC
from .http import get_json

MAX_SIDE_DEG = 30.0
MAX_ITEMS = 3000
GRID_SIDE = 240  # cells along the longer side


def search(bbox: tuple[float, float, float, float], start: date, end: date) -> list[dict]:
    """Sentinel-1 GRD items intersecting the box from ``start`` to ``end`` inclusive."""
    query = dict(
        collections=COLLECTION,
        bbox=",".join(f"{v:.5f}" for v in bbox),
        datetime=f"{start.isoformat()}T00:00:00Z/{end.isoformat()}T23:59:59Z",
        limit=250,
    )
    url: str | None = f"{STAC}/search?{urlencode(query)}"
    items: list[dict] = []
    while url and len(items) < MAX_ITEMS:
        page = get_json(url)
        items += page.get("features", [])
        url = next(
            (link["href"] for link in page.get("links", []) if link.get("rel") == "next"), None
        )
    return items


def coverage(bbox: tuple[float, float, float, float], day: date, days: int) -> dict:
    """Acquisition days per cell over ``day`` +- ``days``, and the footprints on ``day``."""
    w, s, e, n = bbox
    if e - w > MAX_SIDE_DEG or n - s > MAX_SIDE_DEG:
        raise ValueError(
            f"zoom in: coverage is computed for views up to {MAX_SIDE_DEG:.0f} degrees"
        )
    start, end = day - timedelta(days=days), day + timedelta(days=days)
    items = search(bbox, start, end)
    res = max(max(e - w, n - s) / GRID_SIDE, 0.005)
    width, height = max(1, math.ceil((e - w) / res)), max(1, math.ceil((n - s) / res))
    transform = from_bounds(w, n - height * res, w + width * res, n, width, height)
    per_day: dict[str, list] = defaultdict(list)
    footprints = []
    view = box(*bbox)
    for it in items:
        geom = shape(it["geometry"])
        if not geom.is_valid:
            geom = geom.buffer(0)
        when = it["properties"]["datetime"]
        per_day[when[:10]].append(geom)
        if when[:10] == day.isoformat():
            footprints.append(
                dict(
                    id=it["id"],
                    start_utc=when,
                    platform=it["properties"].get("platform"),
                    orbit=it["properties"].get("sat:orbit_state"),
                    geometry=mapping(geom.intersection(view.buffer(1.0)).simplify(0.01)),
                )
            )
    counts = np.zeros((height, width), dtype=np.uint16)
    for geoms in per_day.values():
        counts += rasterize(
            [(g, 1) for g in geoms],
            out_shape=(height, width),
            transform=transform,
            fill=0,
            all_touched=True,
            dtype="uint8",
        )
    return dict(
        bbox=[w, n - height * res, w + width * res, n],
        resolution_deg=res,
        width=width,
        height=height,
        start=start.isoformat(),
        end=end.isoformat(),
        days_in_range=(end - start).days + 1,
        days_with_imagery=len(per_day),
        max_days=int(counts.max()) if counts.size else 0,
        counts=counts.tolist(),
        footprints=footprints,
        items=len(items),
        truncated=len(items) >= MAX_ITEMS,
    )
