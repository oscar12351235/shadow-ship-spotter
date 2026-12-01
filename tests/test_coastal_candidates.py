from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from rasterio.io import MemoryFile
from rasterio.transform import from_origin, xy
from rasterio.warp import transform

from shadow_ship_spotter.ml import candidates as c
from shadow_ship_spotter.ml.candidate_review import sample
from shadow_ship_spotter.ml.rtc_review import window_labels


def test_water_override_missing_coverage_and_coastal_margin():
    cover = np.full((61, 61), 50, dtype="uint8")
    owi = np.zeros(cover.shape)
    cover[20, 20] = 80
    owi[20, 20] = 1
    cover[45, 45] = 0
    cover[58, 58] = 0
    owi[58, 58] = -32768
    water, search = c.water_domain(cover, owi)
    assert water[20, 20] and not water[18, 19] and water[45, 45]
    assert search[30, 20] and not search[31, 20] and not search[58, 58]


def test_coastal_patch_scoring_is_tile_and_unit_consistent():
    # A bright waterfront target crosses tile edges and a weaker target sits on water.
    grid = from_origin(500000, 700000, 10, 10)
    db = np.full((96, 120), -20.0, dtype="float32")
    db[42, 63] = 2
    db[65, 87] = -1
    db[55, 62] = -32768
    cover = np.full(db.shape, 80, dtype="uint8")
    cover[:, :69] = 50
    from contextlib import ExitStack
    from datetime import UTC, datetime

    scene = SimpleNamespace(
        alias="s",
        id="scene",
        time=SimpleNamespace(
            start=datetime(2020, 1, 1, tzinfo=UTC), end=datetime(2020, 1, 1, tzinfo=UTC)
        ),
    )
    labels = pd.DataFrame(dict(row=[42, 65, 55], col=[63, 87, 62], domain="outside_water_search"))
    runs = []
    with ExitStack() as stack:

        def band(array):
            mem = stack.enter_context(MemoryFile())
            ds = stack.enter_context(
                mem.open(
                    driver="GTiff",
                    height=96,
                    width=120,
                    count=1,
                    dtype=array.dtype,
                    nodata=0 if array.dtype == np.uint8 else -32768,
                    transform=grid,
                    crs="EPSG:32631",
                )
            )
            ds.write(array, 1)
            return ds

        native, land = band(db), band(cover)
        linear = band(np.where(db == -32768, -32768, np.power(10, db / 10)))
        for b, rtc, side in ((native, False, 32), (native, False, 150), (linear, True, 32)):
            result = c.scan_grid(scene, labels.copy(), b, b, None, [land], rtc, side)
            runs.append(result)
    for result in runs:
        assert result.labels.domain.to_list() == ["scored", "scored", "missing_radar"]
        assert result.area == runs[0].area
        np.testing.assert_array_equal(
            result.candidates[["row", "col"]], runs[0].candidates[["row", "col"]]
        )
        np.testing.assert_allclose(
            result.candidates[c.FEATURES].to_numpy(dtype=float),
            runs[0].candidates[c.FEATURES].to_numpy(dtype=float),
            rtol=1e-5,
            atol=1e-5,
        )
    assert (42, 63) in set(runs[0].candidates[["row", "col"]].itertuples(index=False, name=None))


def test_review_targets_and_budget_include_unresolved_and_excluded():
    p = pd.DataFrame(
        dict(
            row=[0, 60, 120, 240],
            col=[0] * 4,
            score=[9.0, 8.0, 7.0, 6.0],
            candidate_id=list("abcd"),
            scene="x",
        )
    )
    labels = pd.DataFrame(
        dict(
            row=[0, 60, 240],
            col=[0] * 3,
            target=["vessel", "vessel", "non_vessel"],
            scored=[True, False, True],
            review_id=list("123"),
            shore_km=[0, 1, np.nan],
        )
    )
    s = c.Scan(None, p, labels, 40)
    policy = c.operating_points(s, "score")
    assert policy["recall"]["recall_all"] == 0.5
    assert policy["recall"]["candidates"] == 1
    assert policy["budget"]["candidates"] == 3
    assert policy["budget"]["additional_reviews_per_100km2"] == 5
    report, _, _ = c.evaluate(s, 6)
    assert (report["known_false"], report["unresolved"], report["found"]) == (1, 2, 1)


def test_review_training_keeps_background_separate_and_exports_scores(monkeypatch):
    pytest.importorskip("sklearn")
    from shadow_ship_spotter.ml import candidate_priority as cp

    a = np.arange(80)
    peaks = pd.DataFrame(dict(row=50 * a, col=0, x=a % 7, scene="s", candidate_id=a.astype(str)))
    labels = pd.DataFrame(
        dict(
            row=50 * a[:36],
            col=0,
            scored=True,
            review_id=a[:36].astype(str),
            target=np.where(a[:36] % 2, "non_vessel", "vessel"),
        )
    )
    labels.loc[1, "row"] = 3  # conflicting classes are too close to trust either peak
    scan = c.Scan(None, peaks, labels, 100)
    recorded = {}
    original = cp.GradientBoostingClassifier.fit

    def capture(self, features, target, **kwargs):
        original(self, features, target, **kwargs)
        recorded["scores"] = self.decision_function(peaks[["x"]])
        return self

    monkeypatch.setattr(cp.GradientBoostingClassifier, "fit", capture)
    model, used = cp.fit([scan], ["x"])
    assert "0" not in set(used.candidate_id)
    assert set(used.outcome) == {"matched_vessel", "reviewed_non_vessel", "unreviewed_background"}
    np.testing.assert_allclose(cp.scores(peaks, model), recorded["scores"], atol=1e-12)


def test_rtc_labels_use_geography_and_preserve_missing_shore_distance():
    with (
        MemoryFile() as mem,
        mem.open(
            driver="GTiff",
            height=10,
            width=10,
            count=1,
            dtype="uint8",
            transform=from_origin(500000, 700000, 10, 10),
            crs="EPSG:32631",
        ) as ds,
    ):
        x, y = xy(ds.transform, [4, 5, 20], [2, 5, 1])
        lon, lat = transform(ds.crs, "EPSG:4326", x, y)
        df = pd.DataFrame(
            dict(
                scene_id="scene",
                source=["manual", "ais", "ais/manual"],
                detect_id=list("abc"),
                detect_lat=lat,
                detect_lon=lon,
                is_vessel=True,
                detect_scene_row=4000,
                detect_scene_column=2000,
                distance_from_shore_km=9999.99,
            )
        )
        result = window_labels(df, "scene", ds)
        assert result[["row", "col"]].values.tolist() == [[4, 2]]
        assert result.review_id.tolist() == ["a"] and result.shore_km.isna().all()


def test_candidate_review_sampling_replays_without_order_dependence():
    a = np.arange(80)
    cands = pd.DataFrame(
        dict(candidate_id=a.astype(str), row=a, col=a, power_ratio=a, outcome="unassociated")
    )
    lab = pd.DataFrame(dict(review_id=a.astype(str), row=a, col=a, scored=False, target="vessel"))
    first = sample(cands, lab)
    pd.testing.assert_frame_equal(first, sample(cands.iloc[::-1], lab.iloc[::-1]))
    assert first.brightness_quartile.value_counts().to_dict() == {0: 8, 1: 6, 2: 6, 3: 6, 4: 6}


def test_missing_worldcover_requires_explicit_network(tmp_path):
    pins = {
        "tiles": {
            "N00E000": {
                "file": "ESA_WorldCover_10m_2020_v100_N00E000_Map.tif",
                "sha256": "0" * 64,
                "size": 30,
            }
        }
    }
    with pytest.raises(ValueError, match="--online"):
        c.worldcover(tmp_path, pins, "N00E000", False)


def test_repeat_acquisition_and_wrong_radar_product_rejected(tmp_path):
    pytest.importorskip("sklearn")
    parent = "S1A_IW_GRDH_1SDV_20200126T052956_20200126T053025_030967_038E50_B43E"
    scan = SimpleNamespace(scene=SimpleNamespace(id=parent, origin=SimpleNamespace(product="rtc")))
    with pytest.raises(ValueError, match="repeats an acquisition"):
        c.fit_policy([scan], scan, tmp_path, dict(evaluation=[]))
    with pytest.raises(ValueError, match="original radar product"):
        c.export(scan, {"product": "xview3-db-10m"}, tmp_path / "test")
    assert list(tmp_path.iterdir()) == []


def test_queue_ties_and_recall_ceiling():
    labels = pd.DataFrame(
        dict(
            row=[0, 50, 100],
            col=0,
            review_id=list("abc"),
            target="vessel",
            scored=[True, True, False],
            shore_km=np.nan,
        )
    )
    peaks = pd.DataFrame(
        dict(row=[50, 150, 0, 500], col=0, candidate_id=list("wxyz"), score=[9.0, 9.0, 8.0, 7.0])
    )
    policy = c.operating_points(c.Scan(None, peaks, labels, 10), "score")
    assert policy["budget"]["candidates"] == 0  # equal scores cannot be split to meet the budget
    assert policy["recall"]["threshold"] == 8 and policy["recall"]["found"] == 2
