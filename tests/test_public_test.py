from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from shadow_ship_spotter.ml import public_test as pt
from shadow_ship_spotter.ml.reveal import Frame


def test_regions():
    assert pt.region(4.0) == "West Africa"
    assert pt.region(43.5) == "Mediterranean and Adriatic"
    assert pt.region(58.0) == "North Sea, Norway and Iceland"


def test_inverse_geolocation_recovers_native_pixels():
    gcps = [
        [r, c, 8.0 + 0.0001 * c, 55.0 - 0.0001 * r, 0.0]
        for r in np.linspace(0, 9999, 6)
        for c in np.linspace(0, 19999, 6)
    ]
    inv = pt._inverse(gcps, None, 20_000, 10_000)
    rc = inv(np.array([[8.5, 54.7], [8.0001, 54.9999]]))
    assert rc[0] == pytest.approx([3000, 5000], abs=0.5)
    assert rc[1] == pytest.approx([1, 1], abs=0.5)


def test_public_labels_are_placed_filtered_and_typed():
    frame = Frame(8.0, 55.0)

    class Geo:
        def __init__(self):
            self.frame = frame

        def pixel(self, xy):  # 10 m pixels, rows southward from the origin
            return np.column_stack([-xy[:, 1] / 10, xy[:, 0] / 10])

    k = 180 / np.pi / 6_371_000
    table = pd.DataFrame(
        dict(
            scene_id=["a", "a", "a", "b"],
            detect_id=["v", "n", "far", "other"],
            detect_lon=[8.0 + 500 * k / np.cos(np.radians(55)), 8.0, 9.0, 8.0],
            detect_lat=[55.0 - 300 * k, 55.0 - 20 * k, 55.0, 55.0],
            is_vessel=[True, False, True, True],
            source=["manual", "ais/manual", "manual", "manual"],
            distance_from_shore_km=[1.5, 9999.99, 3.0, 2.0],
        )
    )
    win = SimpleNamespace(height=100, width=100)
    labels = pt.window_labels(table, "a", win, Geo())
    assert labels.review_id.tolist() == ["v", "n"]
    assert labels[["row", "col"]].to_numpy().tolist() == [[30, 50], [2, 0]]
    assert labels.target.tolist() == ["vessel", "non_vessel"]
    assert labels.shore_km.iloc[0] == 1.5 and np.isnan(labels.shore_km.iloc[1])


def test_only_a_catalogue_404_excludes_and_downloads_retry(monkeypatch):
    from shadow_ship_spotter.data.contracts import SourceError, State

    assert pt.absent(SourceError(State.UNAVAILABLE, "HTTP 404"))
    assert not pt.absent(SourceError(State.UNAVAILABLE, "provider request failed (URLError)"))
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise SourceError(State.UNAVAILABLE, "provider request failed (URLError)")
        return "ok"

    assert pt.with_retries(flaky) == "ok" and len(calls) == 3

    def missing():
        raise SourceError(State.UNAVAILABLE, "HTTP 404")

    with pytest.raises(SourceError):
        pt.with_retries(missing)
