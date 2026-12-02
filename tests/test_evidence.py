"""Evidence beyond AIS, observation export and the coverage grid."""

import io
import json
import zipfile
from datetime import UTC, date, datetime

import pytest

from shadow_ship_spotter.api import export
from shadow_ship_spotter.data import coverage
from shadow_ship_spotter.ml import evidence

SQUARE = {
    "type": "Polygon",
    "coordinates": [[[119, 25], [121, 25], [121, 26], [119, 26], [119, 25]]],
}


def detection(i, lon, lat, status="unmatched", queue="budget"):
    return dict(
        type="Feature",
        geometry=dict(type="Point", coordinates=[lon, lat]),
        properties=dict(
            kind="detection",
            id=f"d{i}",
            queue=queue,
            rank=i,
            score=1.0,
            radar_contrast=10.0,
            imaged_utc="2026-11-24T10:09:00.000Z",
            status=status,
            status_reason="no AIS presence nearby",
        ),
    )


def result(points, day="2026-11-24T10:08:56+00:00", footprint=SQUARE):
    feats = [detection(i, lo, la, *rest) for i, (lo, la, *rest) in enumerate(points, 1)]
    return dict(
        type="FeatureCollection",
        features=feats,
        metadata=dict(
            scene=f"S1D_{day[:10]}",
            acquisition_utc=[day, day],
            aoi=[119.5, 25.2, 120.5, 25.8],
            aoi_coverage_fraction=1.0,
            footprint=footprint,
            counts=dict(detections=len(feats)),
            model=dict(name="chip_cnn_v1", sha256="abc"),
            caution="test",
        ),
    )


def test_persistence_marks_repeated_positions_but_keeps_ais_matches():
    main = result([(120.0, 25.5), (120.1, 25.5), (120.2, 25.5, "matched")])
    other = result([(120.0001, 25.5001), (120.2, 25.5)], day="2026-11-19T10:00:57+00:00")
    summary = evidence.persistence(main, [other])
    status = [f["properties"]["status"] for f in main["features"]]
    assert status == ["fixed_structure", "unmatched", "matched"]
    assert summary["persistent"] == 2 and summary["newly_fixed"] == 1
    assert main["features"][0]["properties"]["persistence"] == dict(
        passes_checked=1, seen_on=["2026-11-19"]
    )
    assert main["metadata"]["counts"]["status_fixed_structure"] == 1


def test_persistence_only_counts_passes_that_imaged_the_detection():
    narrow = {
        "type": "Polygon",
        "coordinates": [[[119, 25], [120.05, 25], [120.05, 26], [119, 26], [119, 25]]],
    }
    main = result([(120.0, 25.5), (120.1, 25.5)])
    other = result(
        [(120.0, 25.5), (120.1, 25.5)], day="2026-11-19T10:00:57+00:00", footprint=narrow
    )
    evidence.persistence(main, [other])
    props = [f["properties"] for f in main["features"]]
    assert [p["persistence"]["passes_checked"] for p in props] == [1, 0]
    assert [p["status"] for p in props] == ["fixed_structure", "unmatched"]


def gfw_cell(lon, lat, matched, n=1, flag=None):
    return dict(
        geometry=dict(coordinates=[lon, lat]),
        properties=dict(matched_to_ais=matched, detections=n, flag=flag, date="2026-11-24"),
    )


def test_gfw_matches_become_vessel_level_ais_matches_one_detection_per_vessel():
    main = result([(120.0, 25.5), (120.001, 25.5), (120.3, 25.5), (120.4, 25.7)])
    cells = [
        gfw_cell(120.0, 25.5, True, flag="CHN"),
        gfw_cell(120.3, 25.5, False),
        gfw_cell(118, 25, True),
    ]
    s = evidence.gfw_corroboration(main, cells, radius_m=1100)
    props = [f["properties"] for f in main["features"]]
    assert [p["status"] for p in props] == ["matched", "unmatched", "unmatched", "unmatched"]
    assert props[0]["match_level"] == "gfw-vessel" and "CHN" in props[0]["status_reason"]
    assert props[2]["gfw"]["detected"] and props[2]["gfw"]["matched_to_ais"] is False
    assert "gfw" not in props[1] and "gfw" not in props[3]
    assert (s["cells"], s["vessels"], s["matched_by_gfw"], s["cells_with_our_detection"]) == (
        2,
        2,
        1,
        2,
    )
    assert evidence.gfw_corroboration(main, None, 1100) == dict(available=False)


def test_ais_expectation_separates_time_of_day():
    t = lambda d, h, m: datetime(2026, 11, d, h, m, tzinfo=UTC)  # noqa: E731
    passes = [t(19, 10, 1), t(15, 21, 51), t(12, 10, 9)]
    cells = [
        dict(properties=dict(date="2026-11-19", detections=4, matched_to_ais=True)),
        dict(properties=dict(date="2026-11-19", detections=1, matched_to_ais=False)),
        dict(properties=dict(date="2026-11-15", detections=5, matched_to_ais=False)),
        dict(properties=dict(date="2026-11-12", detections=2, matched_to_ais=True)),
    ]
    out = evidence.ais_expectation(cells, passes, t(24, 10, 8), 60)
    assert out["same_time_of_day"] == dict(detections=7, matched=6, share=0.857, passes=2)
    assert out["all_passes"] == dict(detections=12, matched=6, share=0.5, passes=3)
    night = evidence.ais_expectation(cells, passes, t(27, 21, 51), 60)
    assert night["same_time_of_day"]["share"] == 0.0
    assert evidence.window_before(t(24, 10, 8), 60) == [
        ("2026-09-25", "2026-10-25"),
        ("2026-10-25", "2026-11-24"),
    ]


def test_observation_zip_is_self_describing():
    main = result([(120.0, 25.5, "matched"), (120.1, 25.5, "unmatched", "high_recall")])
    main["features"][0]["properties"]["chip_png_base64"] = "iVBORw0KGgo="
    main["metadata"]["ais_expectation"] = dict(
        window=["2026-09-25", "2026-11-24"],
        time_of_day_utc="10:08",
        same_time_of_day=dict(detections=400, matched=240, share=0.6, passes=8),
        all_passes=dict(detections=525, matched=240, share=0.457, passes=14),
    )
    z = zipfile.ZipFile(io.BytesIO(export.observation_zip(main, "0123456789abcdef", None)))
    assert set(z.namelist()) == {
        "summary.md",
        "detections.csv",
        "observation.geojson",
        "chips/0001.png",
    }
    md = z.read("summary.md").decode()
    assert "Observation 0123456789abcdef" in md and "60% on 8 passes near 10:08 UTC" in md
    assert "| Matched to AIS | 1 | 1 |" in md and "Budget queue:" in md
    assert "chip_png_base64" not in z.read("observation.geojson").decode()
    assert z.read("detections.csv").decode().splitlines()[0].startswith("id,queue,rank")


def test_coverage_counts_distinct_days_per_cell(monkeypatch):
    def item(day, west):
        geom = {
            "type": "Polygon",
            "coordinates": [[[west, 0], [west + 1, 0], [west + 1, 1], [west, 1], [west, 0]]],
        }
        return dict(
            id=f"S1_{day}_{west}",
            geometry=geom,
            properties=dict(datetime=f"{day}T10:00:00Z", platform="sentinel-1c"),
        )

    items = [item("2026-11-20", 0), item("2026-11-20", 0.5), item("2026-11-22", 0)]
    monkeypatch.setattr(coverage, "search", lambda bbox, a, b: items)
    out = coverage.coverage((0.0, 0.0, 2.0, 1.0), date(2026, 11, 20), 7)
    assert out["days_with_imagery"] == 2 and out["max_days"] == 2
    assert len(out["footprints"]) == 2 and out["start"] == "2026-11-13"
    grid = out["counts"]
    mid = grid[len(grid) // 2]
    assert (mid[1], mid[150], mid[-2]) == (2, 1, 0)  # both days; day 20 only; never
    with pytest.raises(ValueError):
        coverage.coverage((0.0, 0.0, 40.0, 1.0), date(2026, 11, 20), 7)
    assert json.dumps(out)
