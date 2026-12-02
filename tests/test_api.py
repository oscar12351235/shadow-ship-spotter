import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from shadow_ship_spotter.api import app as api  # noqa: E402
from shadow_ship_spotter.data import gfw  # noqa: E402
from shadow_ship_spotter.data.contracts import SourceError, State  # noqa: E402

SCENE = "S1B_IW_GRDH_1SDV_20190318T104813_20190318T104842_015408_01CDA6_F3BE"


def fake_detect(
    data,
    scene,
    bbox,
    ais=None,
    online=False,
    with_chips=True,
    progress=None,
    radar_png=None,
    presence=None,
):
    for stage in ("resolving product", "scoring candidates"):
        progress(stage)
    if bbox[0] < -170:
        raise ValueError("no imagery for this test box")
    overlay = None
    if radar_png is not None:
        radar_png.parent.mkdir(parents=True, exist_ok=True)
        radar_png.write_bytes(b"\x89PNG fake")
        overlay = dict(bounds=[[bbox[1], bbox[0]], [bbox[3], bbox[2]]], band="VV")
    return dict(
        type="FeatureCollection",
        features=[
            dict(
                type="Feature",
                geometry=dict(type="Point", coordinates=[bbox[0], bbox[1]]),
                properties=dict(kind="detection", status="insufficient", queue="budget"),
            )
        ],
        metadata=dict(
            schema="sss-detections/1",
            scene=scene,
            ais=str(ais) if ais else None,
            radar_overlay=overlay,
        ),
    )


def fake_discover(data, area, window, online=False):
    scene = SimpleNamespace(
        id=SCENE,
        origin=SimpleNamespace(source="pc"),
        time=SimpleNamespace(
            start=datetime(2019, 3, 18, 10, 48, 13, tzinfo=UTC),
            end=datetime(2019, 3, 18, 10, 48, 42, tzinfo=UTC),
        ),
    )
    footprint = {
        "type": "Polygon",
        "coordinates": [[[110, 18], [111, 18], [111, 19], [110, 19], [110, 18]]],
    }
    hit = SimpleNamespace(
        scene=scene,
        covers_aoi=True,
        intersection_bounds=area,
        footprint=footprint,
        aoi_fraction=1.0,
    )
    return SimpleNamespace(state=State.COMPLETE, hits=(hit,))


@pytest.fixture
def client(tmp_path):
    return TestClient(
        api.create_app(
            tmp_path, online=False, detect_fn=fake_detect, discover_fn=fake_discover, map_build=None
        )
    )


def wait(client, job_id):
    for _ in range(100):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["state"] in ("done", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_health_and_cors(client):
    r = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_scenes_lists_detectable_acquisitions_and_rejects_bad_boxes(client):
    r = client.get("/api/scenes", params={"date": "2019-03-18", "bbox": "110.2,18.2,110.7,18.6"})
    body = r.json()
    assert r.status_code == 200 and body["scenes"][0]["detectable"] is True
    assert body["scenes"][0]["bbox_fraction"] == pytest.approx(1.0)
    assert body["scenes"][0]["footprint"]["type"] == "Polygon"
    week = {"date": "2019-03-15", "end": "2019-03-21", "bbox": "110.2,18.2,110.7,18.6"}
    assert client.get("/api/scenes", params=week).json()["end"] == "2019-03-21"
    month = {"date": "2019-01-01", "end": "2019-03-21", "bbox": "110.2,18.2,110.7,18.6"}
    assert client.get("/api/scenes", params=month).status_code == 422
    assert (
        client.get("/api/scenes", params={"date": "2019-03-18", "bbox": "1,2,3"}).status_code == 422
    )
    bad = {"date": "2019-03-18", "bbox": "110.7,18.2,110.2,18.6"}
    assert client.get("/api/scenes", params=bad).status_code == 422


def test_detection_job_lifecycle_and_cache(client):
    req = dict(scene=SCENE, bbox=[110.2, 18.2, 110.7, 18.6])
    r = client.post("/api/detections", json=req)
    assert r.status_code == 202
    job = wait(client, r.json()["id"])
    assert job["state"] == "done" and job["stage"] == "scoring candidates"
    geo = client.get(job["result_url"])
    assert geo.status_code == 200 and geo.json()["metadata"]["scene"] == SCENE
    overlay = geo.json()["metadata"]["radar_overlay"]
    assert overlay["url"] == f"/api/detections/{job['key']}/radar.png"
    png = client.get(overlay["url"])
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert client.get("/api/detections/0000000000000000/radar.png").status_code == 404
    again = client.post("/api/detections", json=req).json()
    assert again["state"] == "done" and again["cached"] is True and again["key"] == job["key"]


def test_failures_are_reported_not_raised(client):
    r = client.post("/api/detections", json=dict(scene=SCENE, bbox=[-179.0, 0.0, -178.0, 1.0]))
    job = wait(client, r.json()["id"])
    assert job["state"] == "failed" and "no imagery" in job["error"]
    danish = client.post(
        "/api/detections", json=dict(scene=SCENE, bbox=[110, 18, 111, 19], ais="danish")
    )
    job = wait(client, danish.json()["id"])
    assert job["state"] == "failed" and "Danish AIS" in job["error"]
    assert (
        client.post(
            "/api/detections", json=dict(scene="not-a-scene", bbox=[0, 0, 1, 1])
        ).status_code
        == 422
    )
    assert client.get("/api/jobs/nope").status_code == 404
    assert client.get("/api/detections/../../etc").status_code == 404


def test_ais_without_a_source_says_insufficient(client):
    r = client.get("/api/ais", params={"scene": SCENE, "bbox": "110.2,18.2,110.7,18.6"})
    assert r.status_code == 200 and r.json()["available"] is False
    assert "insufficient AIS information" in r.json()["message"]


def test_gfw_events_are_context_features(monkeypatch):
    pages = [
        dict(
            entries=[
                dict(
                    start="2019-03-18T00:00:00Z",
                    end="2019-03-18T05:00:00Z",
                    position=dict(lat=18.4, lon=110.5),
                    vessel=dict(name="X", ssvid="412000000", flag="CHN", id="abc"),
                ),
                dict(start="s", end="e", position={}),
            ],
            nextOffset=None,
        )
    ]
    calls = []

    def fake_call(path, params, body=None, method="POST"):
        calls.append((path, body["datasets"][0]))
        return pages[0]

    monkeypatch.setattr(gfw, "_call", fake_call)
    features = gfw.events((110.2, 18.2, 110.7, 18.6), "2019-03-17", "2019-03-19", ("fishing",))
    assert len(features) == 1 and features[0]["properties"]["kind"] == "gfw_event"
    assert features[0]["properties"]["mmsi"] == "412000000"
    assert calls == [("/events", gfw.EVENT_DATASETS["fishing"])]
    with pytest.raises(ValueError):
        gfw.events((0, 0, 1, 1), "2020-01-01", "2020-01-02", ("tracks",))

    def unavailable(*args, **kwargs):
        raise SourceError(State.UNAVAILABLE, "HTTP 404")

    monkeypatch.setattr(
        gfw,
        "_call",
        lambda *a, **k: dict(
            entries=[
                {
                    "public-global-presence:v3": [
                        dict(
                            date="2020-09-28 17:00",
                            flag="DNK",
                            hours=2,
                            lat=55.4,
                            lon=8.1,
                            vesselIDs=2,
                        )
                    ]
                }
            ]
        ),
    )
    cells = gfw.presence((7.5, 55.1, 8.7, 55.8), "2020-09-28", "2020-09-29")
    assert cells[0]["properties"] == dict(
        kind="gfw_presence", hour_utc="2020-09-28 17:00", flag="DNK", vessel_hours=2, vessels=2
    )
    monkeypatch.setattr(gfw, "_call", lambda *a, **k: dict(entries=[{"x": None}]))
    assert gfw.presence((0, 0, 1, 1), "2020-01-01", "2020-01-02") == []
    monkeypatch.setattr(gfw, "_call", unavailable)
    assert gfw.presence_status() == dict(
        available=False, state=State.UNAVAILABLE, detail="HTTP 404"
    )


def test_request_keys_ignore_naming_and_tiny_float_noise():
    a = api.DetectRequest(scene=SCENE, bbox=(110.2, 18.2, 110.7, 18.6))
    b = api.DetectRequest(scene=SCENE.rsplit("_", 1)[0], bbox=(110.2000000001, 18.2, 110.7, 18.6))
    assert api.request_key(a, "m") == api.request_key(b, "m")
    assert api.request_key(a, "m") != api.request_key(a, "other-model")
    assert json.dumps(api.DEV_ORIGINS)


def test_root_serves_the_built_map_or_explains_how(tmp_path):
    build = tmp_path / "dist"
    build.mkdir()
    (build / "index.html").write_text("<!doctype html><title>map</title>")
    with_map = TestClient(
        api.create_app(
            tmp_path,
            online=False,
            detect_fn=fake_detect,
            discover_fn=fake_discover,
            map_build=build,
        )
    )
    page = with_map.get("/?bbox=1,2,3,4")
    assert page.status_code == 200 and "<title>map</title>" in page.text
    assert with_map.get("/api/health").json()["status"] == "ok"
    without = TestClient(
        api.create_app(
            tmp_path, online=False, detect_fn=fake_detect, discover_fn=fake_discover, map_build=None
        )
    )
    body = without.get("/").json()
    assert "npm run build" in body["build_the_map"] and body["api_reference"] == "/docs"


def test_ais_sources_offer_danish_on_demand_and_gfw_presence(tmp_path, monkeypatch):
    from shadow_ship_spotter import config

    north_sea = "S1A_IW_GRDH_1SDV_20200928T171800_20200928T171831_034562_0405EA_F164"
    monkeypatch.setattr(config, "get_secret", lambda name: "token")
    offline = api.ais_sources(tmp_path, north_sea, (7.95, 55.3, 8.45, 55.6), online=False)
    assert [s["id"] for s in offline] == ["gfw-presence"]
    online = api.ais_sources(tmp_path, north_sea, (7.95, 55.3, 8.45, 55.6), online=True)
    assert [s["id"] for s in online] == ["danish", "gfw-presence"]
    assert online[0]["level"] == "position" and online[0]["ready"] is False
    assert online[1]["level"] == "cell"
    hainan = api.ais_sources(tmp_path, SCENE, (110.2, 18.2, 110.7, 18.6), online=True)
    assert [s["id"] for s in hainan] == ["gfw-presence"]
    monkeypatch.setattr(config, "get_secret", lambda name: None)
    assert api.ais_sources(tmp_path, SCENE, (110.2, 18.2, 110.7, 18.6), online=True) == []


def test_sources_and_gfw_detection_endpoints(client, monkeypatch):
    r = client.get(f"/api/ais/sources?scene={SCENE}&bbox=110.2,18.2,110.7,18.6")
    assert r.status_code == 200 and r.json()["scene"] == SCENE
    feature = dict(
        type="Feature",
        geometry=dict(type="Point", coordinates=[114.2, 10.1]),
        properties=dict(kind="gfw_detection", matched_to_ais=False),
    )
    monkeypatch.setattr(gfw, "detections", lambda kind, box, start, end: [feature])
    q = "bbox=114,10,115,11&start=2026-10-01&end=2026-10-31"
    r = client.get(f"/api/context/gfw-detections?kind=sentinel2&{q}")
    assert r.status_code == 200 and r.json()["features"] == [feature]
    assert "Sentinel-2" in r.json()["metadata"]["source"]
    assert client.get(f"/api/context/gfw-detections?kind=viirs&{q}").status_code == 422
    long = "bbox=114,10,115,11&start=2026-08-01&end=2026-10-31"
    assert client.get(f"/api/context/gfw-detections?kind=sar&{long}").status_code == 422


def test_export_zip_and_evidence_flag_in_the_cache_key(client, tmp_path):
    job = client.post(
        "/api/detections", json=dict(scene=SCENE, bbox=[110.2, 18.2, 110.7, 18.6])
    ).json()
    done = wait(client, job["id"])
    key = done["result_url"].rsplit("/", 1)[1]
    r = client.get(f"/api/detections/{key}/export.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    import io
    import zipfile

    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "summary.md" in names and "detections.csv" in names
    assert list((tmp_path / "processed/exports").glob("observation-*.zip"))
    assert client.get("/api/detections/0000000000000000/export.zip").status_code == 404
    with_evidence = api.DetectRequest(scene=SCENE, bbox=(110.2, 18.2, 110.7, 18.6))
    without = api.DetectRequest(scene=SCENE, bbox=(110.2, 18.2, 110.7, 18.6), evidence=False)
    assert api.request_key(with_evidence, "m") != api.request_key(without, "m")
