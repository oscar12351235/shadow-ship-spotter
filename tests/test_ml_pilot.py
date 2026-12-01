from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from shadow_ship_spotter.cli import main
from shadow_ship_spotter.ml.cfar import Settings, _scan, assign, detect_tile


class ArrayBand:
    """Windowed raster fixture with real missing-value masks."""

    def __init__(self, values):
        self.values = np.ma.masked_invalid(values)
        self.shape = self.values.shape

    def read(self, index, *, window, **kwargs):
        ys, xs = window.toslices()
        return self.values[ys, xs]


def test_cfar_linear_power_guard_and_missing_support():
    bands = np.full((2, 91, 91), -20.0)
    bands[1, 45, 45] = 0.0
    bands[0, 3, 3] = 10.0
    bands[0, 58, 60] = np.nan
    sea = np.ones(bands.shape[1:], dtype=bool)
    sea[30, 30] = False
    bands[:, 30, 30] = 12.0
    hits, scores, winner, valid = detect_tile(bands, sea, Settings())
    assert np.argwhere(hits).tolist() == [[45, 45]]
    assert scores[45, 45] == pytest.approx(100)
    assert winner[45, 45] == 1
    assert not valid[3, 3] and not valid[30, 30] and not valid[58, 60]


def test_tile_halo_matches_whole_scene_and_exclusion_reasons():
    bands = np.full((2, 128, 128), -20.0, dtype=np.float32)
    bands[0, 63, 64] = 1
    bands[1, 68, 64] = -1
    bands[1, 100, 31] = 0
    bands[1, 70, 65] = np.nan
    mask = np.zeros((128, 128), dtype=np.int16)
    mask[:, :25] = 1
    labels = pd.DataFrame({"row": [63, 48, 70, 64], "col": [64, 18, 65, 26]})
    runs = []
    for side in (32, 180):
        frame = labels.copy()
        peaks, area = _scan(
            ArrayBand(bands[0]), ArrayBand(bands[1]), ArrayBand(mask), frame, Settings(), side
        )
        assert frame.domain.to_list() == [
            "scored",
            "outside_ocean_mask",
            "missing_band_data",
            "insufficient_reference_water",
        ]
        runs.append((peaks, area))
    assert runs[0] == runs[1]
    assert [point[:2] for point in runs[0][0]] == [(63, 64)]


def test_point_assignment_preserves_cardinality_and_limits_distance():
    reviewed = np.array([[0, 0], [0, 3], [0, 20]])
    candidates = np.array([[0, 1], [0, -2]])
    pairs = assign(reviewed, candidates, 2)
    assert sorted(pairs) == [(0, 1, 2), (1, 0, 2)]
    assert assign(reviewed, np.empty((0, 2)), 2) == []


def test_failed_pilot_does_not_publish_partial_run(tmp_path):
    output = tmp_path / "run"
    assert main(["--data", str(tmp_path), "pilot", "lagos", "--output", str(output)]) == 2
    assert list(tmp_path.iterdir()) == []


def test_centre_chip_padding_and_joint_mask():
    pytest.importorskip("torch")
    pytest.importorskip("sklearn")
    from shadow_ship_spotter.ml.classifiers import centre_chip

    bands = np.ma.array(np.ones((2, 80, 80)), mask=False)
    bands[:, 4, 1] = [3, 4]
    bands.mask[0, 4, 2] = True
    chip = centre_chip(bands, (1, 4))
    np.testing.assert_array_equal(chip[:, 24, 24], [3, 4])
    assert np.isnan(chip[:, 24, 25]).all() and np.isnan(chip[:, 24, :23]).all()


def test_models_frozen_before_holdout_and_reusable(tmp_path, monkeypatch):
    import json
    from contextlib import nullcontext

    pytest.importorskip("torch")
    pytest.importorskip("sklearn")
    from shadow_ship_spotter.ml import classifiers as ml

    rng = np.random.default_rng(16)
    splits = {}
    seen = []
    for split in ("train", "validation", "test"):
        y = np.array([0, 1] * 6)
        a = rng.normal(-20, 2, size=(len(y), 2, 48, 48)).astype("float32")
        a[y == 1, :, 22:26, 22:26] += 11
        splits[split] = ml.Chips(a, y, pd.DataFrame(dict(split=split, target=y)), [])

    def load(ds, name):
        seen.append(name)
        if name == "test":
            frozen = json.loads((tmp_path / "frozen.json").read_text())
            assert set(frozen["selected"]) == {"features", "cnn"}
            assert all((tmp_path / file).is_file() for file in frozen["model_files"])
        return splits[name]

    monkeypatch.setattr(
        ml, "TrainingSet", lambda *_: nullcontext(SimpleNamespace(manifest_sha256="fixture"))
    )
    monkeypatch.setattr(ml, "load_split", load)
    monkeypatch.setattr(ml, "EPOCHS", (1, 2))
    ml.run(Path("unused"), tmp_path)
    assert seen == ["train", "validation", "test"]
    table = pd.read_csv(tmp_path / "chip_predictions.csv").query("split == 'test'")
    kwargs = dict(product="xview3-db-10m", bands=("VV", "VH"))
    for name, scores in ml.predict_chips(tmp_path, splits["test"].x, **kwargs).items():
        np.testing.assert_allclose(scores, table[name + "_score"], rtol=1e-6)
    with pytest.raises(ValueError, match="calibrated"):
        ml.predict_chips(tmp_path, splits["test"].x, product="s1-grd-dn", bands=("VV", "VH"))
    with pytest.raises(ValueError, match="ordered"):
        ml.predict_chips(tmp_path, splits["test"].x, product="xview3-db-10m", bands=("VH", "VV"))
    (tmp_path / "features.npz").write_bytes(b"damaged")
    with pytest.raises(ValueError, match="integrity"):
        ml.predict_chips(tmp_path, splits["test"].x, **kwargs)
