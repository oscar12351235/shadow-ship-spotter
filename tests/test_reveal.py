import numpy as np
import pandas as pd
import pytest

from shadow_ship_spotter.ml import reveal


class FlatGeometry:
    """Rows run north (the flight direction) and columns east (ground range), 10 m pixels."""

    def pixel(self, xy):
        xy = np.atleast_2d(xy)
        return np.column_stack([xy[:, 1] / 10, xy[:, 0] / 10])

    def axes(self, rows, cols):
        n = len(np.atleast_1d(rows))
        return np.tile([1.0, 0.0], (n, 1)), np.tile([0.0, 1.0], (n, 1))

    def incidence(self, cols):
        return np.full(len(np.atleast_1d(cols)), 35.0)


def test_slant_range_matches_spherical_geometry():
    r = reveal.slant_range_m(np.array([30.0, 35.0, 46.0]))
    assert r[1] == pytest.approx(827_000, rel=0.01)
    assert np.all(np.diff(r) > 0) and r[0] > reveal.ORBIT_ALTITUDE_M


def test_closing_target_appears_ahead_along_track():
    geo = FlatGeometry()
    xy = np.array([[1000.0, 1000.0], [1000.0, 1000.0], [1000.0, 1000.0]])
    # West (towards near range) at 5 m/s, east at 5 m/s, and north along track.
    vel = np.array([[-5.0, 0.0], [5.0, 0.0], [0.0, 5.0]])
    offset, shift = reveal.radar_displacement(geo, xy, vel)
    expected = reveal.slant_range_m(35.0) * 5 * np.sin(np.radians(35)) / reveal.SATELLITE_SPEED_MS
    assert shift[0] == pytest.approx(expected) and offset[0, 1] == pytest.approx(expected)
    assert shift[1] == pytest.approx(-expected) and shift[2] == pytest.approx(0.0)
    assert 300 < expected < 400


def test_track_positions_interpolate_dead_reckon_or_mark_stale():
    frame = reveal.Frame(8.0, 55.0)
    k = 180 / np.pi / reveal.EARTH_RADIUS_M
    rows = []
    # Vessel 1: reports 60 s either side of t = 1000, moving 600 m north.
    rows += [(111111111, 940.0, 8.0, 55.0), (111111111, 1060.0, 8.0, 55.0 + 600 * k)]
    # Vessel 2: one report 120 s before, 10 kn due east.
    rows += [(222222222, 880.0, 8.1, 55.0)]
    # Vessel 3: one report 25 minutes before.
    rows += [(333333333, -500.0, 8.2, 55.0)]
    ais = pd.DataFrame(rows, columns=["mmsi", "t", "lon", "lat"]).assign(
        sog_kn=[5.0, 5.0, 10.0, 3.0],
        cog_deg=[0.0, 0.0, 90.0, 0.0],
        name="",
        ship_type="",
        transponder="Class A",
        length_m=np.nan,
    )
    v = reveal.track_positions(ais, frame, lambda xy: 1000.0).set_index("mmsi")
    assert v.loc[111111111, "method"] == "interpolated"
    assert v.loc[111111111, "y"] - frame.xy(8.0, 55.0)[0, 1] == pytest.approx(300, abs=1)
    assert v.loc[222222222, "method"] == "dead_reckoned"
    east = v.loc[222222222, "x"] - frame.xy(8.1, 55.0)[0, 0]
    assert east == pytest.approx(10 * reveal.KNOT_MS * 120, rel=1e-3)
    assert v.loc[333333333, "method"] == "stale" and v.loc[333333333, "gap_s"] == 1500


def test_classify_statuses():
    geo = FlatGeometry()
    vessels = pd.DataFrame(
        dict(
            mmsi=[1, 2],
            x=[0.0, 20_000.0],
            y=[0.0, 0.0],
            vx=[0.0, 0.0],
            vy=[0.0, 0.0],
            method=["interpolated", "stale"],
            gap_s=[5.0, 1200.0],
            sog_kn=[0.0, 0.0],
        )
    )
    heard = reveal.cKDTree(np.array([[0.0, 0.0], [3000.0, 0.0]]))
    structures = reveal.cKDTree(np.array([[5000.0, 100.0]]))
    det = np.array(
        [
            [100.0, 0.0],  # matched to vessel 1
            [3000.0, 3000.0],  # reception within 10 km, nothing nearby: unmatched
            [5000.0, 0.0],  # 100 m from a mapped structure
            [40_000.0, 0.0],  # no regularly heard vessel within 10 km
            [20_100.0, 0.0],  # could be a vessel last reported 20 minutes earlier
        ]
    )
    status, mmsi, dist, ok, live, stale = reveal.classify(
        det, vessels, geo, heard, 300.0, 1.0, structures
    )
    assert status.tolist() == [
        "matched",
        "unmatched",
        "fixed_structure",
        "insufficient",
        "insufficient",
    ]
    assert mmsi[0] == 1 and dist[0] == pytest.approx(100.0)
    assert bool(live.detected.iloc[0]) and len(stale) == 1


def test_reception_needs_regular_reports():
    frame = reveal.Frame(8.0, 55.0)
    ais = pd.DataFrame(
        dict(
            mmsi=[1, 1, 1, 2, 2],
            t=[0.0, 10.0, 20.0, 0.0, 600.0],
            lon=[8.0, 8.0, 8.0, 9.0, 9.0],
            lat=[55.0, 55.0, 55.0, 55.0, 55.0],
        )
    )
    tree = reveal.reception(ais, frame)
    pts = frame.xy(np.array([8.05, 9.0]), np.array([55.0, 55.0]))
    assert reveal.covered(pts, tree).tolist() == [True, False]
    assert not reveal.covered(pts, None).any()
