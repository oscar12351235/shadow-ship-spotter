import json

import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from shadow_ship_spotter.ml import inference


def product(width=20_000, height=16_000):
    # Rows run south, columns east: 0.0001 degree per pixel around 8 E, 55 N.
    gcps = [
        [r, c, 8.0 + 0.0001 * c, 55.0 - 0.0001 * r, 0.0]
        for r in np.linspace(0, height - 1, 5)
        for c in np.linspace(0, width - 1, 5)
    ]
    footprint = box(8.0, 55.0 - 0.0001 * (height - 1), 8.0 + 0.0001 * (width - 1), 55.0)
    return inference.Product("S1A_X", "S1A_X_PARENT", width, height, gcps, footprint)


def test_window_covers_the_box_with_a_margin():
    p = product()
    window, coverage = inference.plan_window(p, None, (8.2, 54.5, 8.4, 54.7))
    col, row, w, h = window
    assert coverage == pytest.approx(1.0)
    assert col <= 2000 - 64 + 1 and col + w >= 4000 + 64 - 1
    assert row <= 3000 - 64 + 1 and row + h >= 5000 + 64 - 1


def test_no_imagery_partial_coverage_and_size_limit():
    p = product()
    assert inference.plan_window(p, None, (10.0, 50.0, 10.1, 50.1)) == (None, 0.0)
    window, coverage = inference.plan_window(p, None, (9.9, 54.5, 10.1, 54.6))
    assert 0 < coverage < 1 and window[0] + window[2] == p.width
    with pytest.raises(ValueError, match="split it"):
        inference.plan_window(p, None, (8.0, 53.6, 9.9, 55.0))


def test_ais_contract_accepts_iso_times_and_fills_optional_columns(tmp_path):
    path = tmp_path / "ais.csv"
    pd.DataFrame(
        dict(
            mmsi=[2, 1],
            time=["2020-09-28T17:18:05Z", "2020-09-28T17:18:00Z"],
            lon=[8, 8],
            lat=[55, 55],
        )
    ).to_csv(path, index=False)
    ais = inference.load_ais(path)
    assert ais.mmsi.tolist() == [1, 2] and ais.t.iloc[0] == pytest.approx(1601313480.0)
    assert {"sog_kn", "cog_deg", "name", "ship_type", "transponder", "length_m"} <= set(ais)
    pd.DataFrame(dict(mmsi=[1], lon=[8.0], lat=[55.0])).to_csv(path, index=False)
    with pytest.raises(ValueError, match="lacks"):
        inference.load_ais(path)


def test_outputs_are_strict_json_and_keyed_by_scene_and_box(tmp_path):
    a = inference.default_output(tmp_path, "S1A_IW_GRDH_1SDV_X_Y_Z_W_ABCD", (1, 2, 3, 4))
    b = inference.default_output(tmp_path, "S1A_IW_GRDH_1SDV_X_Y_Z_W", (1, 2, 3, 4))
    assert a == b and a.name.startswith("S1A_IW_GRDH_1SDV_X_Y_Z_W_")
    dest = inference.write(dict(type="FeatureCollection", features=[]), tmp_path / "x.geojson")
    assert json.loads(dest.read_text())["type"] == "FeatureCollection"
    with pytest.raises(ValueError):
        inference.write(dict(value=float("nan")), tmp_path / "y.geojson")
