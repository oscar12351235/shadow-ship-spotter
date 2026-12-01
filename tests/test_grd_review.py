from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import from_origin
from rasterio.windows import Window

from shadow_ship_spotter.ml import grd
from shadow_ship_spotter.ml import grd_review as gr
from shadow_ship_spotter.ml.candidates import Scan, evaluate


def calibration_xml(lines, pixels, values, tag="sigmaNought", root="calibration", lst=None):
    lst = lst or "calibrationVectorList"
    vectors = "".join(
        f"<{lst[:-4]}><line>{line}</line><pixel>{' '.join(map(str, pixels))}</pixel>"
        f"<{tag}>{' '.join(map(str, row))}</{tag}></{lst[:-4]}>"
        for line, row in zip(lines, values, strict=True)
    )
    return f"<{root}><{lst}>{vectors}</{lst}></{root}>"


def test_choose_window_prefers_dense_cluster_and_stays_inside():
    rows = np.r_[np.full(5, 900), 10, 20]
    cols = np.r_[np.arange(5) + 900, 10, 20]
    col, row = grd.choose_window(rows, cols, width=1000, height=1000, size=256, step=64)
    assert row <= 900 < row + 256 and col <= 904 < col + 256
    assert row + 256 <= 1000 and col + 256 <= 1000
    # Ties go to the smallest row, then column.
    assert grd.choose_window(np.array([]), np.array([]), 1000, 1000, 256, 64) == (0, 0)
    with pytest.raises(ValueError):
        grd.choose_window(rows, cols, width=100, height=1000, size=256)


def test_vector_grid_is_bilinear_and_sigma0_uses_annotation():
    xml = calibration_xml([0, 10], [0, 10], [[100, 200], [300, 400]])
    root = grd.ET.fromstring(xml)
    grid = grd._vector_grid(
        root, "calibrationVectorList", "sigmaNought", np.r_[0, 5, 10], np.r_[0, 5]
    )
    assert grid[1].tolist() == pytest.approx([200, 250])
    flat = calibration_xml([0, 10], [0, 10], [[500, 500], [500, 500]]).encode()
    dn = np.array([[0, 50], [500, 5000]], dtype="uint16")
    db = grd.sigma0_db(dn, flat, 0, 0)
    assert np.isnan(db[0, 0])
    assert db[1, 0] == pytest.approx(0.0, abs=1e-5)
    assert db[1, 1] == pytest.approx(20.0, abs=1e-4)
    assert db[0, 1] == pytest.approx(-20.0, abs=1e-4)


def test_thermal_noise_range_times_azimuth_blocks():
    noise = (
        "<noise>"
        + calibration_xml(
            [0, 10],
            [0, 10],
            [[2500, 2500], [2500, 2500]],
            "noiseRangeLut",
            "x",
            "noiseRangeVectorList",
        )[3:-4]
        + "<noiseAzimuthVectorList>"
        "<noiseAzimuthVector><swath>IW1</swath><firstAzimuthLine>0</firstAzimuthLine>"
        "<firstRangeSample>0</firstRangeSample><lastAzimuthLine>10</lastAzimuthLine>"
        "<lastRangeSample>4</lastRangeSample><line>0 10</line>"
        "<noiseAzimuthLut>2 2</noiseAzimuthLut></noiseAzimuthVector>"
        "</noiseAzimuthVectorList></noise>"
    ).encode()
    root = grd.ET.fromstring(noise)
    az = grd._azimuth_noise(root, np.arange(3), np.arange(8))
    assert (az[:, :5] == 2).all() and (az[:, 5:] == 1).all()
    gain = calibration_xml([0, 10], [0, 10], [[100, 100], [100, 100]]).encode()
    dn = np.full((2, 8), 100, dtype="uint16")
    kept = grd.sigma0_db(dn, gain, 0, 0)
    removed = grd.sigma0_db(dn, gain, 0, 0, noise)
    assert kept == pytest.approx(np.zeros_like(kept), abs=1e-5)
    # 10000 - 2 x 2500 leaves half the power in the first five columns.
    assert removed[:, :5] == pytest.approx(np.full((2, 5), -3.0103), abs=1e-3)
    assert removed[:, 5:] == pytest.approx(np.full((2, 3), -1.2494), abs=1e-3)


def test_geolocation_interpolates_rectilinear_control_points():
    gcps = [
        [r, c, 3 + 0.001 * c, 6 - 0.001 * r + 1e-7 * r * c, 0] for r in (0, 100) for c in (0, 200)
    ]
    geo = grd.Geolocation(gcps)
    lon, lat = geo(np.array([50.0]), np.array([100.0]))
    assert lon[0] == pytest.approx(3.1) and lat[0] == pytest.approx(5.95 + 5e-4)
    with pytest.raises(ValueError):
        grd.Geolocation(gcps[:3])


def test_sea_level_correction_moves_raised_points_towards_near_range(tmp_path):
    # Range (pixel) increases eastward at the equator; 0.001 degree is about 111 m.
    flat = [[r, c, 0.001 * c, -0.001 * r, 0.0] for r in (0, 100, 200) for c in (0, 100, 200)]
    raised = [[r, c, x, y, 1000.0 if c == 100 else z] for r, c, x, y, z in flat]
    lon_flat, _ = grd.Geolocation(flat)(np.array([100.0]), np.array([100.0]))
    lon_plain, _ = grd.Geolocation(raised, sea_level=False)(np.array([100.0]), np.array([100.0]))
    lon_sea, lat_sea = grd.Geolocation(raised)(np.array([100.0]), np.array([100.0]))
    assert lon_plain[0] == lon_flat[0] == pytest.approx(0.1)
    theta = np.radians(grd.iw_incidence_deg(0.5))
    shift_m = (lon_flat[0] - lon_sea[0]) * np.pi / 180 * grd.EARTH_RADIUS_M
    assert shift_m == pytest.approx(1000 / np.tan(theta), rel=1e-3)
    assert lat_sea[0] == pytest.approx(-0.1)
    # With a 40 m geoid, sea control points (z = 0) move 40 x cot(theta) away from the sensor.
    path = tmp_path / "geoid.tif"
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=8,
        height=8,
        count=1,
        dtype="float32",
        crs="EPSG:4979",
        transform=from_origin(-1, 1, 0.25, 0.25),
    ) as dst:
        dst.write(np.full((8, 8), 40, dtype="float32"), 1)
    geoid = grd.Geoid(path)
    assert geoid(np.array([0.1]), np.array([-0.1]))[0] == pytest.approx(40)
    lon_g, _ = grd.Geolocation(flat, geoid=geoid)(np.array([100.0]), np.array([100.0]))
    away_m = (lon_g[0] - lon_flat[0]) * np.pi / 180 * grd.EARTH_RADIUS_M
    assert away_m == pytest.approx(40 / np.tan(theta), rel=1e-3)


def test_sarfish_rows_count_from_the_last_line():
    assert gr.native_row([0, 10, 19500], 19501).tolist() == [19500, 19490, 0]


def test_worldcover_tile_names_and_codes_agree():
    for lon, lat, name in [(3.4, 6.4, "N06E003"), (-22.9, 65.7, "N63W024"), (8.8, -1.1, "S03E006")]:
        assert grd.tile_name(lon, lat) == name
        assert grd.tile_codes(np.array([lon]), np.array([lat]))[0] == grd.code_of(name)


def test_water_layers_sample_worldcover_and_treat_absent_tiles_as_ocean(tmp_path):
    # A WorldCover-like tile covering 3..6 E, 6..9 N at 0.01 degree: land west of 4.5 E.
    path = tmp_path / "tile.tif"
    arr = np.full((300, 300), 80, dtype="uint8")
    arr[:, :150] = 10
    arr[210:, :] = 0  # unclassified open ocean beyond the coastal buffer, south of 6.9 N
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=300,
        height=300,
        count=1,
        dtype="uint8",
        crs="EPSG:4326",
        transform=from_origin(3, 9, 0.01, 0.01),
        nodata=0,
    ) as dst:
        dst.write(arr, 1)
    # A 40 x 40 radar window spanning 4.4..4.6 E at 7 N, and a second straddling 6 E.
    gcps = [[r, c, 4.4 + 0.005 * c, 7.0 - 0.001 * r, 0] for r in (0, 40) for c in (0, 40)]
    cover, fallback = grd.water_layers(grd.Geolocation(gcps), [0, 0, 40, 40], {"N06E003": path})
    assert (cover[:, :15] == 10).all() and (cover[:, 25:] == 80).all()
    assert (fallback == -32768).all()
    gcps = [[r, c, 4.4 + 0.005 * c, 6.92 - 0.001 * r, 0] for r in (0, 40) for c in (0, 40)]
    cover, fallback = grd.water_layers(grd.Geolocation(gcps), [0, 0, 40, 40], {"N06E003": path})
    assert (cover[:15] != 0).all() and (cover[25:] == 0).all()
    assert (fallback[25:] == 0).all() and (fallback[:15] == -32768).all()
    gcps = [[r, c, 5.9 + 0.005 * c, 7.0 - 0.001 * r, 0] for r in (0, 40) for c in (0, 40)]
    cover, fallback = grd.water_layers(
        grd.Geolocation(gcps), [0, 0, 40, 40], {"N06E003": path, "N06E006": None}
    )
    assert (cover[:, :15] == 80).all() and (cover[:, 25:] == 0).all()
    assert (fallback[:, 25:] == 0).all() and (fallback[:, :15] == -32768).all()


def test_label_response_finds_bright_centres():
    rng = np.random.default_rng(0)
    vv = rng.normal(-25, 1, (200, 200)).astype("float32")
    vh = vv - 6
    rows, cols = np.array([50, 100, 150]), np.array([60, 110, 160])
    vv[rows, cols] = 5
    vh[rows, cols] = -5
    r = gr.label_response((vv, vh), rows, cols)
    assert r["labels"] == 3 and r["vv"]["peak_offset_px"] == [0, 0]
    assert r["brightest_within_50m"]["within_10m"] == 1.0
    assert gr.label_response((vv, vh), np.array([5]), np.array([5]))["labels"] == 0


def test_array_band_reads_windows():
    band = grd.ArrayBand(np.arange(12, dtype="float32").reshape(3, 4))
    assert band.read(1, window=Window(1, 1, 2, 2)).tolist() == [[5, 6], [9, 10]]
    masked = grd.ArrayBand(np.array([[np.nan, 1.0]])).read(1, Window(0, 0, 2, 1), masked=True)
    assert masked.mask.tolist() == [[True, False]]


def synthetic_scan(seed):
    rng = np.random.default_rng(seed)
    n, m = 60, 400
    labels = pd.DataFrame(
        dict(
            review_id=[f"r{i}" for i in range(n)],
            row=rng.integers(0, 500, n),
            col=rng.integers(0, 500, n),
            target=rng.choice(["vessel", "non_vessel", "unknown"], n, p=[0.6, 0.3, 0.1]),
            shore_km=rng.choice([0.5, 3.0, np.nan], n),
        )
    )
    labels["scored"] = rng.random(n) > 0.1
    near = labels.sample(40, random_state=seed)
    cand = pd.DataFrame(
        dict(
            row=np.r_[near.row + rng.integers(-15, 16, 40), rng.integers(0, 500, m - 40)],
            col=np.r_[near.col + rng.integers(-15, 16, 40), rng.integers(0, 500, m - 40)],
            score=rng.random(m),
        )
    )
    cand["candidate_id"] = [f"c{i}" for i in range(m)]
    scene = SimpleNamespace(alias=f"s{seed}")
    return Scan(scene, cand, labels, 25.0)


def test_pool_matches_single_scene_evaluation_exactly():
    scans = [synthetic_scan(1), synthetic_scan(2)]
    pool = gr.Pool(scans)
    for t in (0.0, 0.3, 0.7, 0.95):
        parts = pool.per_scan(t, "score")
        for s, p in zip(scans, parts, strict=True):
            m, *_ = evaluate(s, t)
            assert p["found"] == m["found"]
            assert p["nearshore_found"] == m["nearshore_found"]
            assert p["assigned_within_50m"] == m["assigned_within_50m"]
            assert p["candidates"] == m["candidates"]
            assert p["known_false"] == m["known_false"]
            assert p["candidates"] - p["found"] == m["known_false"] + m["unresolved"]
        pooled = gr.Pool.combine(parts, t)
        assert pooled["reviewed_vessels"] == sum((s.labels.target == "vessel").sum() for s in scans)
    points = pool.points("score")
    assert points["recall"]["recall_all"] >= 0.0
    assert (
        points["budget"]["additional_reviews_per_100km2"] <= 5.0
        or points["budget"]["candidates"] <= 1
    )


def test_freeze_takes_each_queue_from_its_best_field():
    def trial(field, recall, extra, budget_found):
        return dict(
            field=field,
            recall=dict(recall_all=recall, additional_reviews_per_100km2=extra, threshold=1.0),
            budget=dict(found=budget_found, additional_reviews_per_100km2=4.0, threshold=2.0),
        )

    frozen = gr.freeze([trial("score", 0.90, 80.0, 30), trial("review_score", 0.90, 40.0, 25)])
    assert frozen["recall_field"] == "review_score" and frozen["budget_field"] == "score"
    # A field that misses the recall target loses to one that meets it, whatever its workload.
    frozen = gr.freeze([trial("score", 0.92, 90.0, 1), trial("review_score", 0.85, 10.0, 1)])
    assert frozen["recall_field"] == "score"


def test_tradeoff_is_monotone_as_the_cutoff_loosens():
    pool = gr.Pool([synthetic_scan(3)])
    curve = gr.tradeoff(pool, "score", points=20)
    recall = [m["recall_all"] for m in curve]
    workload = [m["additional_reviews_per_100km2"] for m in curve]
    assert recall == sorted(recall) and workload == sorted(workload)
    assert curve[-1]["candidates"] == len(pool.scans[0].candidates)
