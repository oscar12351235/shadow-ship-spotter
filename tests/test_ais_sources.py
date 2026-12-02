"""On-demand Danish AIS, cell-level AIS presence matching and GFW satellite detection layers."""

import io
import zipfile
from datetime import UTC, date, datetime
from types import SimpleNamespace

import numpy as np
import pytest

from shadow_ship_spotter.data import danish_ais, gfw
from shadow_ship_spotter.data.contracts import SourceError
from shadow_ship_spotter.ml import inference

HEADER = (
    "# Timestamp,Type of mobile,MMSI,Latitude,Longitude,Navigational status,ROT,SOG,COG,Heading,"
    "IMO,Callsign,Name,Ship type,Cargo type,Width,Length,Type of position fixing device,Draught,"
    "Destination,ETA,Data source type,A,B,C,D"
)


def day_csv(hours=range(24), per_hour=60) -> str:
    rows = [HEADER]
    for h in hours:
        for i in range(per_hour):
            m, s = divmod(i * 3600 // per_hour, 60)
            mmsi = 219000000 + i % 7
            lon = 8.0 + (i % 7) * 0.01
            rows.append(
                f"27/11/2026 {h:02d}:{m:02d}:{s:02d},Class A,{mmsi},55.5,{lon:.4f},Under way,,"
                f"10.5,90.0,90,Unknown,Unknown,SHIP{i % 7},Cargo,,,120,GPS,,,,AIS,,,,"
            )
        rows.append(
            f"27/11/2026 {h:02d}:30:00,Base Station,2190000,55.5,8.0,,,,,,,,,,,,,,,,,AIS,,,,"
        )
    return "\n".join(rows) + "\n"


class Archive:
    """A zip served by key with HEAD and byte ranges, counting the bytes sent."""

    def __init__(self, files: dict[str, bytes]):
        self.files = {f"{danish_ais.BASE}/{k}": v for k, v in files.items()}
        self.sent = 0

    def head(self, url):
        if url not in self.files:
            return None
        return dict(size=len(self.files[url]), etag="e", last_modified="today")

    def request(self, url, method="GET", start=None, end=None):
        archive = self

        class Body(io.BytesIO):
            status = 206

            def read(self, n=-1):
                chunk = super().read(n)
                archive.sent += len(chunk)
                return chunk

        return Body(self.files[url][start : None if end is None else end + 1])


def zipped(name: str, text: str, zip64: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", "first member")
        with z.open(name, "w", force_zip64=zip64) as f:
            f.write(text.encode())
    return buf.getvalue()


@pytest.fixture
def archive(monkeypatch):
    def install(files):
        a = Archive(files)
        monkeypatch.setattr(danish_ais, "_head", a.head)
        monkeypatch.setattr(danish_ais, "_request", a.request)
        monkeypatch.setattr(
            danish_ais, "_range", lambda u, s, e: a.request(u, start=s, end=e).read()
        )
        monkeypatch.setattr(danish_ais, "BLOCK_BYTES", 4096)
        monkeypatch.setattr(danish_ais, "READ_BYTES", 256)
        return a

    return install


def ts(hour, minute=0):
    return datetime(2026, 11, 27, hour, minute, tzinfo=UTC).timestamp()


def test_streamed_day_matches_a_full_read_and_stops_after_the_window(archive):
    text = day_csv()
    archive({"aisdk-2026-11-27.zip": zipped("aisdk-2026-11-27.csv", text)})
    box = (7.9, 55.4, 8.1, 55.6)
    ais, receipt = danish_ais.positions(date(2026, 11, 27), box, ts(5, 15), ts(5, 45))
    import pandas as pd

    frame = pd.read_csv(io.StringIO(text), usecols=list(danish_ais.COLUMNS))
    full = danish_ais.finish([danish_ais.filter_rows(frame, box, ts(5, 15), ts(5, 45))])
    assert len(ais) == len(full) > 0
    assert ais[["mmsi", "t", "lon", "lat"]].equals(full[["mmsi", "t", "lon", "lat"]])
    assert set(ais.transponder) == {"Class A"} and ais.t.between(ts(5, 15), ts(5, 45)).all()
    assert receipt["read_whole_member"] is False and receipt["reports"] == len(ais)
    assert receipt["bytes_decompressed"] < 0.35 * len(text)  # stopped soon after 05:45 of 24 h
    assert receipt["blocks_parsed"] < 5  # blocks before 05:15 were skipped unparsed


def test_monthly_zip64_member_is_found_and_crc_checked_when_read_whole(archive):
    archive({"2019/aisdk-2019-06.zip": zipped("aisdk-2019-06-14.csv", day_csv(range(3)), True)})
    ais, receipt = danish_ais.positions(date(2019, 6, 14), (7.9, 55.4, 8.1, 55.6), 0, 2e9)
    assert receipt["read_whole_member"] and receipt["crc32_verified"]
    assert receipt["url"].endswith("2019/aisdk-2019-06.zip")
    assert len(ais) == 180  # three hours of seven vessels reporting every minute, Class A only
    with pytest.raises(SourceError):
        danish_ais.positions(date(2019, 6, 15), (7.9, 55.4, 8.1, 55.6), 0, 2e9)


def test_coverage_is_danish_waters_from_2006_until_the_publication_delay():
    assert danish_ais.covers((7.95, 55.3, 8.45, 55.6), date(2020, 9, 28))
    assert not danish_ais.covers((110.2, 18.2, 110.7, 18.6), date(2020, 9, 28))
    assert not danish_ais.covers((7.95, 55.3, 8.45, 55.6), date(2005, 1, 1))
    assert not danish_ais.covers((7.95, 55.3, 8.45, 55.6), datetime.now(UTC).date())


class Frame:
    lon0, lat0 = 8.0, 55.5

    @staticmethod
    def xy(lon, lat):
        k = np.pi / 180 * 6_371_000
        lon, lat = np.asarray(lon, float), np.asarray(lat, float)
        return np.c_[
            (lon - Frame.lon0) * k * np.cos(np.radians(Frame.lat0)), (lat - Frame.lat0) * k
        ]


def cell(lon, lat, hour):
    return dict(geometry=dict(coordinates=[lon, lat]), properties=dict(hour_utc=hour))


def test_cell_level_status_uses_the_overpass_hour_and_reception_radius():
    geo = SimpleNamespace(frame=Frame)
    det = Frame.xy([8.0, 8.05, 9.5], [55.5, 55.5, 55.5])
    presence = [
        cell(8.0, 55.5, "2026-11-27 05:00"),  # at the first detection, overpass hour
        cell(8.05, 55.5, "2026-11-27 07:00"),  # at the second, but two hours later
        cell(8.1, 55.5, "2026-11-27 05:00"),  # 2.5 km east of the second
    ]
    status, reason, near, kept = inference.cell_status(det, presence, geo, ts(5, 30))
    assert len(kept) == 2
    assert list(status) == ["matched", "unmatched", "insufficient"]
    assert "cell level" in reason[0] and np.isnan(near[2])
    assert 980 < inference.cell_match_m(55.5) < 1000 and inference.cell_match_m(18) > 1100


def test_gfw_satellite_detections_carry_sensor_and_ais_match(monkeypatch):
    rows = [
        dict(date="2026-10-03", detections=1, flag="", lat=10.1, lon=114.2, vesselIDs=1),
        dict(date="2026-10-03", detections=2, flag="CHN", lat=10.2, lon=114.3, vesselIDs=2),
    ]
    seen = {}

    def fake_call(path, params, body):
        seen.update(params)
        return dict(entries=[{"public-global-sentinel2-presence:v3": rows}])

    monkeypatch.setattr(gfw, "_call", fake_call)
    f = gfw.detections("sentinel2", (114, 10, 115, 11), "2026-10-01", "2026-10-31")
    assert seen["datasets[0]"] == "public-global-sentinel2-presence:latest"
    assert [x["properties"]["matched_to_ais"] for x in f] == [False, True]
    assert f[1]["properties"]["flag"] == "CHN" and "Sentinel-2" in f[0]["properties"]["sensor"]
    with pytest.raises(ValueError):
        gfw.detections("viirs", (0, 0, 1, 1), "2026-10-01", "2026-10-02")
