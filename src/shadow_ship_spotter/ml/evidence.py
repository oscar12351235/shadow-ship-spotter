"""Evidence beyond AIS for each detection, applied to a finished ``sss-detections/1`` result.

Why: off Pingtan (Fujian) on 27 November 2026, 1 of 113 detections matched AIS at cell level.
Three checks explained it, and each became a step here (``docs/evaluating_detections.md``):

- **Persistence across passes.** Aquaculture stakes, bridge piers, rocks and turbines sit in the
  same place on every pass; vessels move. In the Pingtan zone, 55% of budget-queue detections on
  24 November reappeared within 30 m on 19 or 12 November, against 1.2% by chance (references
  shifted 1 km), and only 5 of the 64 that coincide with GFW's vessels did.
- **GFW's independent radar detections of the same pass.** GFW runs its own detector on
  Sentinel-1 and matches each detection to AIS vessel by vessel. Our detections covered all 39
  (27 November) and 42 (24 November) of GFW's in the zone. Where GFW matched a vessel to AIS, we
  adopt that vessel-level match: GFW's hourly presence cells miss moving vessels (our cell-level
  comparison matched only 19 of the 37 vessels GFW matched on 24 November).
- **The AIS share to expect.** In the same strip GFW matched 56% of its detections on the 10:00
  UTC passes and 0 of 198 on the 21:51 UTC passes. A low match rate on a pass where GFW also
  matches nothing describes the AIS picture there and then, not the detector.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
from scipy.spatial import cKDTree
from shapely.geometry import Point, shape

PERSIST_M = 30.0
EXPECTATION_DAYS = 60
SAME_TIME_S = 90 * 60
EARTH_M_PER_DEG = 111_320.0


def _frame(lat0: float):
    k = np.array([EARTH_M_PER_DEG * np.cos(np.radians(lat0)), 110_540.0])
    return lambda pts: np.asarray(pts, float).reshape(-1, 2) * k


def _detections(result: dict) -> list[dict]:
    return [f for f in result["features"] if f["properties"]["kind"] == "detection"]


def recount(result: dict) -> None:
    det = _detections(result)
    counts = result["metadata"].setdefault("counts", {})
    for k in [k for k in counts if k.startswith("status_")]:
        del counts[k]
    for f in det:
        key = f"status_{f['properties']['status']}"
        counts[key] = counts.get(key, 0) + 1


def persistence(result: dict, references: list[dict], radius_m: float = PERSIST_M) -> dict:
    """Mark detections seen within ``radius_m`` on another pass as fixed structures.

    Detections already matched to AIS keep their status (a moored AIS vessel). Each detection
    records how many reference passes imaged it and on which dates it was seen.
    """
    det = _detections(result)
    refs = []
    for ref in references:
        rd = _detections(ref)
        meta = ref["metadata"]
        refs.append(
            dict(
                scene=meta["scene"],
                date=meta["acquisition_utc"][0][:10],
                footprint=shape(meta["footprint"]),
                points=[f["geometry"]["coordinates"] for f in rd],
            )
        )
    summary: dict[str, Any] = dict(
        radius_m=radius_m,
        references=[
            dict(scene=r["scene"], date=r["date"], detections=len(r["points"])) for r in refs
        ],
        checked=0,
        persistent=0,
        newly_fixed=0,
    )
    if not det or not refs:
        result["metadata"]["persistence"] = summary
        return summary
    lat0 = float(np.mean([f["geometry"]["coordinates"][1] for f in det]))
    xy = _frame(lat0)
    ours = xy([f["geometry"]["coordinates"] for f in det])
    seen: list[list[str]] = [[] for _ in det]
    checked = np.zeros(len(det), dtype=np.int64)
    for r in refs:
        inside = np.array(
            [r["footprint"].contains(Point(f["geometry"]["coordinates"])) for f in det]
        )
        checked += inside
        if not r["points"]:
            continue
        d, _ = cKDTree(xy(r["points"])).query(ours, distance_upper_bound=radius_m)
        for j in np.flatnonzero(inside & (d <= radius_m)).tolist():
            seen[j].append(r["date"])
    for i, f in enumerate(det):
        p = f["properties"]
        p["persistence"] = dict(passes_checked=int(checked[i]), seen_on=seen[i])
        summary["checked"] += int(checked[i] > 0)
        if seen[i]:
            summary["persistent"] += 1
            if p["status"] != "matched":
                summary["newly_fixed"] += p["status"] != "fixed_structure"
                p["status"] = "fixed_structure"
                p["status_reason"] = (
                    f"detected within {radius_m:.0f} m on {', '.join(seen[i])}: a fixed "
                    "structure (aquaculture, pier, rock, turbine) or a long-moored vessel"
                )
    recount(result)
    result["metadata"]["persistence"] = summary
    return summary


def gfw_corroboration(result: dict, cells: list[dict] | None, radius_m: float) -> dict:
    """GFW's own Sentinel-1 detections of the same pass, per 0.01-degree cell.

    Each GFW cell is given to its nearest detections within ``radius_m`` (as many as GFW
    counted in the cell), moving ones before fixed ones. Where GFW matched the vessel to AIS,
    the detection becomes ``matched`` at GFW's vessel level; otherwise it is marked as
    corroborated by GFW and not matched to AIS by GFW.
    """
    meta = result["metadata"]
    if cells is None:
        meta["gfw_same_pass"] = dict(available=False)
        return meta["gfw_same_pass"]
    det = _detections(result)
    footprint = shape(meta["footprint"])
    w, s, e, n = meta["aoi"]
    cells = [
        c
        for c in cells
        if footprint.contains(Point(c["geometry"]["coordinates"]))
        and w <= c["geometry"]["coordinates"][0] <= e
        and s <= c["geometry"]["coordinates"][1] <= n
    ]
    summary: dict[str, Any] = dict(
        available=True,
        source="Global Fishing Watch Sentinel-1 vessel detections, matched to AIS by GFW",
        cells=len(cells),
        vessels=int(sum(c["properties"].get("detections") or 1 for c in cells)),
        matched_by_gfw=int(
            sum(
                c["properties"].get("detections") or 1
                for c in cells
                if c["properties"]["matched_to_ais"]
            )
        ),
        cells_with_our_detection=0,
        our_detections_corroborated=0,
        radius_m=round(radius_m),
    )
    if not det or not cells:
        meta["gfw_same_pass"] = summary
        return summary
    lat0 = float(np.mean([f["geometry"]["coordinates"][1] for f in det]))
    xy = _frame(lat0)
    tree = cKDTree(xy([f["geometry"]["coordinates"] for f in det]))
    taken: set[int] = set()
    for c in sorted(cells, key=lambda c: not c["properties"]["matched_to_ais"]):
        cp = c["properties"]
        near = tree.query_ball_point(xy([c["geometry"]["coordinates"]])[0], radius_m)
        near = [i for i in near if i not in taken]
        if not near:
            continue
        summary["cells_with_our_detection"] += 1
        centre = xy([c["geometry"]["coordinates"]])[0]
        fixed = lambda i: det[i]["properties"]["status"] == "fixed_structure"  # noqa: E731
        near.sort(key=lambda i: (fixed(i), float(np.hypot(*(tree.data[i] - centre)))))
        for i in near[: max(1, int(cp.get("detections") or 1))]:
            taken.add(i)
            p = det[i]["properties"]
            dist = round(float(np.hypot(*(tree.data[i] - centre))))
            p["gfw"] = dict(
                detected=True,
                matched_to_ais=bool(cp["matched_to_ais"]),
                flag=cp.get("flag"),
                cell_distance_m=dist,
            )
            summary["our_detections_corroborated"] += 1
            if cp["matched_to_ais"] and p["status"] != "matched":
                p["status"] = "matched"
                p["match_level"] = "gfw-vessel"
                flag = f" (flag {cp['flag']})" if cp.get("flag") else ""
                p["status_reason"] = (
                    "GFW's radar model detected a vessel in this 0.01° cell on this pass and "
                    f"matched it to AIS vessel by vessel{flag}"
                )
    recount(result)
    meta["gfw_same_pass"] = summary
    return summary


def ais_expectation(
    cells: list[dict], passes: list[datetime], acquired: datetime, window_days: int
) -> dict:
    """The share of GFW's radar detections that GFW matched to AIS in the box over the window
    before the acquisition: on all passes, and on passes within 90 minutes of its time of day.

    ``cells`` are GFW Sentinel-1 detections per day; ``passes`` the Sentinel-1 acquisition times
    over the box in the same window (to tell the time of day of each GFW date).
    """
    by_day: dict[str, list[datetime]] = defaultdict(list)
    for t in passes:
        by_day[t.date().isoformat()].append(t)
    acquired_s = acquired.hour * 3600 + acquired.minute * 60

    def same_time(day: str) -> bool:
        for t in by_day.get(day, []):
            gap = abs(t.hour * 3600 + t.minute * 60 - acquired_s)
            if min(gap, 86_400 - gap) <= SAME_TIME_S:
                return True
        return False

    count = dict(all=0, same=0)
    matched = dict(all=0, same=0)
    dates: dict[str, set[str]] = dict(all=set(), same=set())
    for c in cells:
        p = c["properties"]
        n = int(p.get("detections") or 1)
        for key in ("all", "same") if same_time(p["date"]) else ("all",):
            count[key] += n
            matched[key] += n if p["matched_to_ais"] else 0
            dates[key].add(p["date"])
    start = (acquired.date() - timedelta(days=window_days)).isoformat()

    def pack(key: str) -> dict:
        n, m = count[key], matched[key]
        share = None if n == 0 else round(m / n, 3)
        return dict(detections=n, matched=m, share=share, passes=len(dates[key]))

    return dict(
        source="Global Fishing Watch Sentinel-1 detections and their AIS matching",
        window=[start, acquired.date().isoformat()],
        all_passes=pack("all"),
        same_time_of_day=pack("same"),
        time_of_day_utc=acquired.strftime("%H:%M"),
    )


def window_before(acquired: datetime, days: int = EXPECTATION_DAYS) -> list[tuple[str, str]]:
    """Date ranges (at most 31 days each) covering ``days`` before the acquisition day."""
    end = acquired.date()
    start = end - timedelta(days=days)
    out = []
    while start < end:
        stop = min(end, start + timedelta(days=30))
        out.append((start.isoformat(), stop.isoformat()))
        start = stop
    return out


def same_day(acquired: datetime) -> tuple[str, str]:
    d: date = acquired.date()
    return d.isoformat(), (d + timedelta(days=1)).isoformat()
