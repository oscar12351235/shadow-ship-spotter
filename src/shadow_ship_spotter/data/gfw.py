"""Global Fishing Watch API v3: AIS-derived events as a context layer, and feature status.

Checked with the project token on 2026-12-01:

- **Events** (fishing, AIS gaps, encounters, loitering, port visits) answer, for example 75,271
  fishing events in the South China Sea in March 2019. Each event is an episode with a start, an
  end and one representative position. It is context, never an AIS position at the radar
  overpass, so events are not used for matching.
- **Gridded AIS presence** (``4wings`` report) answers when grouped by flag, hourly at 0.01°.
  It returned 729 records for the North Sea window on 28 September 2020 and 17,108 in the
  Singapore Strait on 18 March 2019. The Hainan box had 7 in the whole of March 2019 and none on
  the overpass day. Grouping by individual vessel answered 404 ("temporarily unavailable
  because of infrastructure constraints and an upstream data dependency issue").
- **Per-position tracks**: no public endpoint answered.

The token comes from ``GFW_API_ACCESS_TOKEN`` (``.env``) and is never logged or returned.
Requests need an explicit User-Agent: the gateway rejects Python's default one.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any
from urllib.parse import urlencode

from ..config import get_secret, load_dotenv
from .contracts import SourceError, State
from .http import USER_AGENT, transfer

BASE = "https://gateway.api.globalfishingwatch.org/v3"
TOKEN = "GFW_API_ACCESS_TOKEN"
EVENT_DATASETS = {
    "fishing": "public-global-fishing-events:latest",
    "gaps": "public-global-gaps-events:latest",
    "encounters": "public-global-encounters-events:latest",
    "loitering": "public-global-loitering-events:latest",
    "port_visits": "public-global-port-visits-events:latest",
}
MAX_EVENTS = 2000


def _token() -> str:
    load_dotenv()
    token = get_secret(TOKEN)
    if not token:
        raise SourceError(State.ACCESS, f"{TOKEN} is not set")
    return token


def _call(path: str, params: dict, body: dict | None = None, method: str = "POST") -> dict:
    request = urllib.request.Request(
        f"{BASE}{path}?{urlencode(params)}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {_token()}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
    )

    def decode(response: Any) -> dict:
        raw = response.read(50_000_001)
        if len(raw) > 50_000_000:
            raise SourceError(State.CORRUPT, "GFW response exceeded size limit")
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise SourceError(State.CORRUPT, "expected a JSON object from GFW")
        return value

    return transfer(request, decode)


def polygon(bbox: tuple[float, float, float, float]) -> dict:
    w, s, e, n = bbox
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def events(
    bbox: tuple[float, float, float, float],
    start: str,
    end: str,
    kinds: tuple[str, ...] = ("fishing", "gaps"),
) -> list[dict]:
    """GFW events intersecting the box and the dates (YYYY-MM-DD), as GeoJSON features."""
    features: list[dict] = []
    for kind in kinds:
        if kind not in EVENT_DATASETS:
            raise ValueError(f"unknown GFW event kind {kind}")
        offset: int | None = 0
        while offset is not None and len(features) < MAX_EVENTS:
            page = _call(
                "/events",
                {"limit": 500, "offset": offset},
                {
                    "datasets": [EVENT_DATASETS[kind]],
                    "startDate": start,
                    "endDate": end,
                    "geometry": polygon(bbox),
                },
            )
            for e in page.get("entries", []):
                pos = e.get("position") or {}
                if "lon" not in pos or "lat" not in pos:
                    continue
                vessel = e.get("vessel") or {}
                features.append(
                    dict(
                        type="Feature",
                        geometry=dict(type="Point", coordinates=[pos["lon"], pos["lat"]]),
                        properties=dict(
                            kind="gfw_event",
                            event_type=kind,
                            start=e.get("start"),
                            end=e.get("end"),
                            vessel_name=vessel.get("name"),
                            mmsi=vessel.get("ssvid"),
                            flag=vessel.get("flag"),
                            gfw_vessel_id=vessel.get("id"),
                        ),
                    )
                )
            offset = page.get("nextOffset")
    return features[:MAX_EVENTS]


def presence(bbox: tuple[float, float, float, float], start: str, end: str) -> list[dict]:
    """Hourly AIS presence in 0.01-degree cells, grouped by flag, as GeoJSON points."""
    page = _call(
        "/4wings/report",
        {
            "spatial-resolution": "HIGH",
            "temporal-resolution": "HOURLY",
            "group-by": "FLAG",
            "datasets[0]": "public-global-presence:latest",
            "date-range": f"{start},{end}",
            "format": "JSON",
        },
        {"geojson": polygon(bbox)},
    )
    entries = page.get("entries") or [{}]
    rows = next(iter(entries[0].values()), None) or []
    return [
        dict(
            type="Feature",
            geometry=dict(type="Point", coordinates=[r["lon"], r["lat"]]),
            properties=dict(
                kind="gfw_presence",
                hour_utc=r.get("date"),
                flag=r.get("flag"),
                vessel_hours=r.get("hours"),
                vessels=r.get("vesselIDs"),
            ),
        )
        for r in rows
        if "lon" in r and "lat" in r
    ]


def presence_density(bbox: tuple[float, float, float, float], start: str, end: str) -> dict:
    """Daily AIS presence on GFW's coarse 0.1-degree grid, summed over flags: where AIS data
    exists, for planning a zone. Returns cells as [lon, lat, vessel_hours]."""
    page = _call(
        "/4wings/report",
        {
            "spatial-resolution": "LOW",
            "temporal-resolution": "ENTIRE",
            "group-by": "FLAG",
            "datasets[0]": "public-global-presence:latest",
            "date-range": f"{start},{end}",
            "format": "JSON",
        },
        {"geojson": polygon(bbox)},
    )
    entries = page.get("entries") or [{}]
    rows = next(iter(entries[0].values()), None) or []
    cells: dict[tuple[float, float], float] = {}
    for r in rows:
        if "lon" in r and "lat" in r:
            k = (round(r["lon"], 2), round(r["lat"], 2))
            cells[k] = cells.get(k, 0.0) + float(r.get("hours") or 0)
    return dict(resolution_deg=0.1, cells=[[lo, la, round(h, 1)] for (lo, la), h in cells.items()])


DETECTION_DATASETS = {
    "sar": ("public-global-sar-presence:latest", "Sentinel-1 radar, GFW model"),
    "sentinel2": ("public-global-sentinel2-presence:latest", "Sentinel-2 optical, GFW model"),
}


def detections(
    kind: str, bbox: tuple[float, float, float, float], start: str, end: str
) -> list[dict]:
    """GFW's own satellite vessel detections per day in 0.01-degree cells.

    A cell with a flag was matched to an AIS vessel by GFW; an empty flag means unmatched. On
    2026-12-01 Sentinel-1 radar detections answered from 2017 to recent weeks (near Hainan in
    October 2025: 270 cell-days, 62 matched), and Sentinel-2 optical detections answered too.
    """
    if kind not in DETECTION_DATASETS:
        raise ValueError(f"unknown GFW detection layer {kind}")
    dataset, sensor = DETECTION_DATASETS[kind]
    page = _call(
        "/4wings/report",
        {
            "spatial-resolution": "HIGH",
            "temporal-resolution": "DAILY",
            "group-by": "FLAG",
            "datasets[0]": dataset,
            "date-range": f"{start},{end}",
            "format": "JSON",
        },
        {"geojson": polygon(bbox)},
    )
    entries = page.get("entries") or [{}]
    rows = next(iter(entries[0].values()), None) or []
    return [
        dict(
            type="Feature",
            geometry=dict(type="Point", coordinates=[r["lon"], r["lat"]]),
            properties=dict(
                kind="gfw_detection",
                sensor=sensor,
                date=r.get("date"),
                detections=r.get("detections"),
                matched_to_ais=bool(r.get("flag")),
                flag=r.get("flag") or None,
            ),
        )
        for r in rows
        if "lon" in r and "lat" in r
    ]


def presence_status() -> dict:
    """Whether GFW's gridded AIS presence answers now (used later as reception evidence)."""
    try:
        _call(
            "/4wings/report",
            {
                "spatial-resolution": "LOW",
                "temporal-resolution": "DAILY",
                "group-by": "FLAG",
                "datasets[0]": "public-global-presence:latest",
                "date-range": "2020-01-01,2020-01-02",
                "format": "JSON",
            },
            {"geojson": polygon((7.5, 55.0, 8.5, 56.0))},
        )
        return dict(available=True)
    except SourceError as exc:
        return dict(available=False, state=exc.state, detail=str(exc))
