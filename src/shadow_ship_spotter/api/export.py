"""Export one observation (a reveal of one zone on one pass) as a self-describing zip.

``summary.md`` is written to be read by a person or pasted into a conversation: what was looked
at, how, what was found, what each status means, and the evidence beyond AIS. The CSV and
GeoJSON carry every detection; ``chips/`` holds the radar patch of each budget-queue detection.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import zipfile
from pathlib import Path

QUEUES = (
    "Budget queue: the top of the ranking, cut for a fixed review workload. On 131 untouched "
    "xView3 acquisitions it found 59% of labelled vessels with 4.6 alerts per 100 km² that "
    "matched no labelled vessel. High-recall queue: a lower cut chosen to miss few vessels; on "
    "the same test it found 86% of labelled vessels with 26 such alerts per 100 km². The budget "
    "queue is part of the high-recall queue."
)
STATUS = {
    "matched": "Matched to AIS",
    "unmatched": "Unmatched (AIS reception shown nearby)",
    "fixed_structure": "Fixed structure",
    "insufficient": "Insufficient AIS information",
}
FIELDS = [
    "id",
    "queue",
    "rank",
    "score",
    "radar_contrast",
    "lat",
    "lon",
    "imaged_utc",
    "status",
    "status_reason",
    "match_level",
    "ais_mmsi",
    "ais_distance_m",
    "shore_m",
    "gfw_detected",
    "gfw_matched_to_ais",
    "gfw_flag",
    "persistence_passes_checked",
    "persistence_seen_on",
]


def rows(result: dict) -> list[dict]:
    out = []
    for f in result["features"]:
        p = f["properties"]
        if p.get("kind") != "detection":
            continue
        gfw = p.get("gfw") or {}
        per = p.get("persistence") or {}
        out.append(
            dict(
                id=p.get("id"),
                queue=p.get("queue"),
                rank=p.get("rank", 0),
                score=p.get("score"),
                radar_contrast=p.get("radar_contrast"),
                lat=f["geometry"]["coordinates"][1],
                lon=f["geometry"]["coordinates"][0],
                imaged_utc=p.get("imaged_utc"),
                status=p.get("status"),
                status_reason=p.get("status_reason"),
                match_level=p.get("match_level"),
                ais_mmsi=p.get("ais_mmsi"),
                ais_distance_m=p.get("ais_distance_m"),
                shore_m=p.get("shore_m"),
                gfw_detected=bool(gfw.get("detected")),
                gfw_matched_to_ais=gfw.get("matched_to_ais"),
                gfw_flag=gfw.get("flag"),
                persistence_passes_checked=per.get("passes_checked"),
                persistence_seen_on=";".join(per.get("seen_on") or []),
            )
        )
    return sorted(out, key=lambda r: r["rank"])


def result_bbox(result: dict) -> list[float]:
    pts = [f["geometry"]["coordinates"] for f in result["features"]] or [[0.0, 0.0]]
    lons, lats = [p[0] for p in pts], [p[1] for p in pts]
    return [min(lons), min(lats), max(lons), max(lats)]


def _counts(table: list[dict], queue: str) -> dict[str, int]:
    sel = [r for r in table if queue == "high_recall" or r["queue"] == "budget"]
    out = {s: 0 for s in STATUS}
    for r in sel:
        out[r["status"]] = out.get(r["status"], 0) + 1
    out["total"] = len(sel)
    return out


def _pct(v) -> str:
    return "n/a" if v is None else f"{100 * v:.0f}%"


def summary_markdown(result: dict, key: str) -> str:
    m = result["metadata"]
    table = rows(result)
    w, s, e, n = m.get("aoi") or result_bbox(result)
    ais = m.get("ais") or {}
    lines = [
        f"# Observation {key}",
        "",
        "Shadow Ship Spotter: Sentinel-1 radar detections compared with AIS and other evidence.",
        "",
        "## What was looked at",
        "",
        f"- **Acquisition:** `{m.get('scene')}`, "
        f"{' to '.join(m.get('acquisition_utc') or ['unknown'])}",
        f"- **Zone:** W {w:.4f}, S {s:.4f}, E {e:.4f}, N {n:.4f}; "
        f"the acquisition covers {100 * m.get('aoi_coverage_fraction', 0):.0f}% of it",
        f"- **Model:** {(m.get('model') or {}).get('name')} "
        f"(`{((m.get('model') or {}).get('sha256') or '')[:12]}`)",
        f"- **AIS source:** {ais.get('source') or 'none'}"
        + (f" (level: {ais.get('level', 'position')})" if ais else ""),
        f"- **Result generated:** {m.get('generated_utc')}",
        "",
        "## Counts",
        "",
        "| Status | Budget queue | High-recall queue |",
        "|---|---:|---:|",
    ]
    b, h = _counts(table, "budget"), _counts(table, "high_recall")
    for k, label in STATUS.items():
        lines.append(f"| {label} | {b[k]} | {h[k]} |")
    lines.append(f"| **All detections** | **{b['total']}** | **{h['total']}** |")
    lines += ["", f"**Queues.** {QUEUES}", ""]
    lines += ["## Evidence beyond AIS", ""]
    exp = m.get("ais_expectation")
    if exp:
        same, every = exp["same_time_of_day"], exp["all_passes"]
        lines.append(
            f"- **AIS share to expect here** ({exp['window'][0]} to {exp['window'][1]}, GFW's "
            f"Sentinel-1 detections matched to AIS by GFW): {_pct(same['share'])} on "
            f"{same['passes']} passes near {exp['time_of_day_utc']} UTC "
            f"({same['matched']} of {same['detections']}); {_pct(every['share'])} on all "
            f"{every['passes']} passes ({every['matched']} of {every['detections']})."
        )
    gfw = m.get("gfw_same_pass") or {}
    if gfw.get("available"):
        lines.append(
            f"- **GFW's radar model on this pass:** {gfw['vessels']} vessels in "
            f"{gfw['cells']} cells, {gfw['matched_by_gfw']} matched to AIS by GFW; "
            f"{gfw['cells_with_our_detection']} of the cells have one of our detections; "
            f"{gfw['our_detections_corroborated']} of our detections are corroborated."
            + (f" {gfw['note']}." if gfw.get("note") else "")
        )
    per = m.get("persistence")
    if per:
        dates = ", ".join(r["date"] for r in per.get("references", [])) or "none found"
        lines.append(
            f"- **Fixed-structure check:** compared with other passes ({dates}) within "
            f"{per['radius_m']:.0f} m; {per['persistent']} of {per['checked']} checked "
            "detections reappear at the same place."
        )
    if m.get("evidence_errors"):
        lines.append(f"- **Steps that failed:** {json.dumps(m['evidence_errors'])}")
    lines += ["", f"**Caution.** {m.get('caution', '')}", ""]
    lines += [
        "## Budget-queue detections",
        "",
        "| Rank | Lat | Lon | Score | Status | GFW | Seen on other passes | Shore (m) |",
        "|---:|---:|---:|---:|---|---|---|---:|",
    ]
    for r in [r for r in table if r["queue"] == "budget"]:
        g = (
            "matched to AIS"
            if r["gfw_matched_to_ais"]
            else ("detected, no AIS" if r["gfw_detected"] else "")
        )
        lines.append(
            f"| {r['rank']} | {r['lat']:.5f} | {r['lon']:.5f} | {r['score']} | "
            f"{STATUS.get(r['status'], r['status'])} | {g} | {r['persistence_seen_on']} | "
            f"{'' if r['shore_m'] is None else r['shore_m']} |"
        )
    lines += [
        "",
        "Every detection, with its status reason, is in `detections.csv`; `observation.geojson` "
        "holds the full result; `chips/` has the 480 m radar patch of each budget-queue "
        "detection, named by rank.",
        "",
    ]
    return "\n".join(lines)


def observation_zip(result: dict, key: str, radar: Path | None) -> bytes:
    table = rows(result)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("summary.md", summary_markdown(result, key))
        text = io.StringIO()
        writer = csv.DictWriter(text, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(table)
        z.writestr("detections.csv", text.getvalue())
        light = json.loads(json.dumps(result))
        for f in light["features"]:
            chip = f["properties"].pop("chip_png_base64", None)
            p = f["properties"]
            if chip and p.get("kind") == "detection" and p.get("queue") == "budget":
                z.writestr(f"chips/{p.get('rank', 0):04d}.png", base64.b64decode(chip))
        z.writestr("observation.geojson", json.dumps(light))
        if radar is not None and radar.exists():
            z.write(radar, "radar.png")
    return buf.getvalue()
