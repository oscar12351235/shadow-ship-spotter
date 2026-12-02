"""Danish Maritime Authority AIS archive, read on demand for one radar overpass.

The archive (public, no login) holds one CSV per day of every AIS message received in and around
Danish waters. Its layout, listed on 2026-12-02:

- 2006-03 to 2023: monthly zips ``YYYY/aisdk-YYYY-MM.zip`` (up to about 17 GB), one CSV per day;
- 2024 to 2025-02-26: daily zips ``YYYY/aisdk-YYYY-MM-DD.zip``;
- from 2025-02-27: daily zips ``aisdk-YYYY-MM-DD.zip`` (about 0.6 GB, 2.9 GB of CSV), published
  about three days after the day.

Rows are in time order (checked on all 10.2 million rows of 2020-09-28), so the reader streams the
day's member with HTTP range requests, decompresses it as it arrives, skips blocks that end
before the window, parses only blocks inside it and stops once past it. A morning overpass reads
about a quarter of the file; an evening one about three quarters. Nothing but the filtered
positions is written to disk.
"""

from __future__ import annotations

import io
import struct
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd

from .contracts import SourceError, State
from .http import USER_AGENT

BASE = "https://s3.eu-central-1.amazonaws.com/aisdata.ais.dk"
# Danish waters, the Skagerrak, the Kattegat, the western Baltic and the eastern North Sea.
COVERAGE = (3.0, 53.5, 17.5, 58.5)
FIRST_DAY = date(2006, 3, 1)
PUBLICATION_LAG_DAYS = 3
COLUMNS = {
    "# Timestamp": "time",
    "Type of mobile": "transponder",
    "MMSI": "mmsi",
    "Latitude": "lat",
    "Longitude": "lon",
    "Navigational status": "status",
    "SOG": "sog_kn",
    "COG": "cog_deg",
    "Name": "name",
    "Ship type": "ship_type",
    "Length": "length_m",
}
TIME_FORMAT = "%d/%m/%Y %H:%M:%S"
BLOCK_BYTES = 16 << 20  # decompressed CSV parsed (or skipped) at a time
READ_BYTES = 1 << 20
TIMEOUT_S = 60


@dataclass(frozen=True)
class Member:
    url: str
    name: str
    offset: int
    compressed: int
    uncompressed: int
    crc32: int
    method: int
    etag: str
    last_modified: str


def covers(bbox: tuple[float, float, float, float], day: date) -> bool:
    """Whether the archive can hold this box and day (it does not check that the file exists)."""
    w, s, e, n = bbox
    cw, cs, ce, cn = COVERAGE
    inside = w < ce and e > cw and s < cn and n > cs
    recent = datetime.now(UTC).date() - timedelta(days=PUBLICATION_LAG_DAYS)
    return inside and FIRST_DAY <= day <= recent


def filter_rows(chunk: pd.DataFrame, bbox, t0: float, t1: float) -> pd.DataFrame:
    """Class A/B positions with nine-digit MMSIs inside a box and a UTC interval.

    The CSV has no timezone. The archived-AIS check found 114 of 115 independent LSEG fixes
    agreeing within 10 s and about 100 m when read as UTC, so it is read as UTC.
    """
    west, south, east, north = bbox
    c = chunk.rename(columns=COLUMNS)
    c = c[
        c.transponder.isin(["Class A", "Class B"])
        & c.mmsi.between(100_000_000, 999_999_999)
        & c.lon.between(west, east)
        & c.lat.between(south, north)
    ]
    if not len(c):
        return c.assign(t=pd.Series(dtype=float))
    t = pd.to_datetime(c.time, format=TIME_FORMAT, utc=True)
    c = c.assign(t=t.astype("int64") / 1e9)
    return c[(c.t >= t0) & (c.t <= t1)]


def finish(parts: list[pd.DataFrame]) -> pd.DataFrame:
    cols = [*COLUMNS.values(), "t"]
    parts = [p for p in parts if len(p)]
    if not parts:
        return pd.DataFrame(columns=cols)
    ais = pd.concat(parts, ignore_index=True).drop_duplicates(["mmsi", "t", "lon", "lat"])
    ais.loc[~ais.sog_kn.between(0, 102.2), "sog_kn"] = np.nan
    ais.loc[~ais.cog_deg.between(0, 359.9), "cog_deg"] = np.nan
    return ais.sort_values(["mmsi", "t"]).reset_index(drop=True)


def _request(url: str, method: str = "GET", start: int | None = None, end: int | None = None):
    headers = {"User-Agent": USER_AGENT}
    if start is not None:
        headers["Range"] = f"bytes={start}-{'' if end is None else end}"
    return urllib.request.urlopen(
        urllib.request.Request(url, method=method, headers=headers), timeout=TIMEOUT_S
    )


def _head(url: str) -> dict | None:
    try:
        with _request(url, "HEAD") as r:
            return dict(
                size=int(r.headers["Content-Length"]),
                etag=(r.headers.get("ETag") or "").strip('"'),
                last_modified=r.headers.get("Last-Modified") or "",
            )
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404):
            return None
        raise SourceError(State.UNAVAILABLE, f"Danish AIS archive answered {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise SourceError(State.UNAVAILABLE, "Danish AIS archive not reachable") from None


def _range(url: str, start: int, end: int) -> bytes:
    for attempt in range(3):
        try:
            with _request(url, start=start, end=end) as r:
                return bytes(r.read())
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.5 * 2**attempt)
    raise SourceError(State.UNAVAILABLE, "Danish AIS archive range read failed")


def _central_directory(url: str, size: int) -> list[dict]:
    tail = _range(url, max(0, size - 65_558), size - 1)
    at = tail.rfind(b"PK\x05\x06")
    if at < 0:
        raise SourceError(State.CORRUPT, "zip end record not found")
    entries, cd_size, cd_offset = struct.unpack("<HII", tail[at + 10 : at + 20])
    locator = tail.rfind(b"PK\x06\x07", 0, at)
    if locator >= 0:  # zip64: the monthly files exceed 4 GB
        (eocd64,) = struct.unpack("<Q", tail[locator + 8 : locator + 16])
        record = _range(url, eocd64, eocd64 + 55)
        entries, cd_size, cd_offset = struct.unpack("<QQQ", record[32:56])
    raw = _range(url, cd_offset, cd_offset + cd_size - 1)
    out, pos = [], 0
    for _ in range(entries):
        if raw[pos : pos + 4] != b"PK\x01\x02":
            raise SourceError(State.CORRUPT, "zip central directory entry malformed")
        method, _, _, crc, csize, usize, nlen, xlen, clen = struct.unpack(
            "<HHHIIIHHH", raw[pos + 10 : pos + 34]
        )
        (offset,) = struct.unpack("<I", raw[pos + 42 : pos + 46])
        name = raw[pos + 46 : pos + 46 + nlen].decode()
        extra = raw[pos + 46 + nlen : pos + 46 + nlen + xlen]
        x = 0
        while x + 4 <= len(extra):  # zip64 extended information replaces 0xFFFFFFFF fields
            tag, length = struct.unpack("<HH", extra[x : x + 4])
            if tag == 1:
                values = iter(struct.unpack(f"<{length // 8}Q", extra[x + 4 : x + 4 + length]))
                if usize == 0xFFFFFFFF:
                    usize = next(values)
                if csize == 0xFFFFFFFF:
                    csize = next(values)
                if offset == 0xFFFFFFFF:
                    offset = next(values)
            x += 4 + length
        out.append(
            dict(name=name, method=method, crc32=crc, csize=csize, usize=usize, offset=offset)
        )
        pos += 46 + nlen + xlen + clen
    return out


def locate(day: date) -> Member:
    """The day's CSV inside the archive, from whichever zip layout holds it."""
    y, ym, d = f"{day:%Y}", f"{day:%Y-%m}", day.isoformat()
    for key in (f"aisdk-{d}.zip", f"{y}/aisdk-{d}.zip", f"{y}/aisdk-{ym}.zip"):
        url = f"{BASE}/{key}"
        head = _head(url)
        if head is None:
            continue
        for e in _central_directory(url, head["size"]):
            if e["name"].rsplit("/", 1)[-1] == f"aisdk-{d}.csv":
                if e["method"] not in (0, 8):
                    raise SourceError(State.INCOMPATIBLE, f"zip method {e['method']}")
                return Member(
                    url=url,
                    name=e["name"],
                    offset=e["offset"],
                    compressed=e["csize"],
                    uncompressed=e["usize"],
                    crc32=e["crc32"],
                    method=e["method"],
                    etag=head["etag"],
                    last_modified=head["last_modified"],
                )
    raise SourceError(State.EMPTY, f"no Danish AIS file for {d}")


def _stream(member: Member, progress: Callable[[str], None] | None):
    """Yield decompressed bytes of the member, resuming the range read after a broken transfer."""
    header = _range(member.url, member.offset, member.offset + 29)
    if header[:4] != b"PK\x03\x04":
        raise SourceError(State.CORRUPT, "zip local header not found")
    nlen, xlen = struct.unpack("<HH", header[26:30])
    start = member.offset + 30 + nlen + xlen
    end = start + member.compressed - 1
    inflate = zlib.decompressobj(-15) if member.method == 8 else None
    read, failures, reported = 0, 0, 0
    while start + read <= end:
        try:
            with _request(member.url, start=start + read, end=end) as r:
                if getattr(r, "status", 206) != 206:
                    raise SourceError(State.INCOMPATIBLE, "archive ignored the byte range")
                while True:
                    block = r.read(READ_BYTES)
                    if not block:
                        break
                    read += len(block)
                    if progress and read - reported >= 50 << 20:
                        reported = read
                        progress(
                            f"reading Danish AIS ({read >> 20} of {member.compressed >> 20} MB)"
                        )
                    yield inflate.decompress(block) if inflate else block
        except (urllib.error.URLError, TimeoutError, OSError, ConnectionError):
            failures += 1
            if failures > 5:
                raise SourceError(State.UNAVAILABLE, "Danish AIS transfer kept failing") from None
            time.sleep(min(8.0, 0.5 * 2**failures))
    if inflate:
        yield inflate.flush()


def _clock(line: bytes) -> float:
    return datetime.strptime(line[:19].decode(), TIME_FORMAT).replace(tzinfo=UTC).timestamp()


def positions(
    day: date,
    bbox: tuple[float, float, float, float],
    t0: float,
    t1: float,
    progress: Callable[[str], None] | None = None,
) -> tuple[pd.DataFrame, dict]:
    """AIS positions inside the box between ``t0`` and ``t1`` (UTC epoch s) on ``day``,
    in the provider-neutral contract, with a provenance record."""
    member = locate(day)
    if progress:
        progress(f"reading Danish AIS ({member.compressed >> 20} MB day file)")
    header: list[str] | None = None
    usecols = list(COLUMNS)
    parts: list[pd.DataFrame] = []
    pending = b""
    crc, seen, complete, parsed_blocks = 0, 0, True, 0

    def parse(lines: bytes) -> None:
        nonlocal parsed_blocks
        parsed_blocks += 1
        frame = pd.read_csv(
            io.BytesIO(lines), names=header, usecols=usecols, low_memory=False, encoding="utf-8"
        )
        parts.append(filter_rows(frame, bbox, t0, t1))

    stream = _stream(member, progress)
    for data in stream:
        crc = zlib.crc32(data, crc)
        seen += len(data)
        pending += data
        if header is None:
            cut = pending.find(b"\n")
            if cut < 0:
                continue
            header = pending[:cut].decode().strip().split(",")
            if not set(usecols) <= set(header):
                raise SourceError(State.INCOMPATIBLE, "Danish AIS columns changed")
            pending = pending[cut + 1 :]
        past = False
        while len(pending) >= BLOCK_BYTES:
            cut = pending.rfind(b"\n", 0, BLOCK_BYTES) + 1 or pending.find(b"\n") + 1
            block, pending = pending[:cut], pending[cut:]
            first = _clock(block)
            last = _clock(block[block.rfind(b"\n", 0, len(block) - 1) + 1 :])
            if first > t1:
                past = True
                break
            if last >= t0:
                parse(block)
        if past:
            complete = False
            stream.close()
            break
    else:
        if pending.strip() and header is not None:
            parse(pending)
    if complete and seen != member.uncompressed:
        raise SourceError(State.CORRUPT, "Danish AIS member shorter than its zip entry")
    if complete and crc != member.crc32:
        raise SourceError(State.CORRUPT, "Danish AIS member CRC32 mismatch")
    ais = finish(parts)
    receipt = dict(
        source="Danish Maritime Authority AIS archive",
        url=member.url,
        member=member.name,
        etag=member.etag,
        last_modified=member.last_modified,
        member_crc32=f"{member.crc32:08x}",
        member_bytes=member.uncompressed,
        bytes_decompressed=seen,
        read_whole_member=complete,
        crc32_verified=complete,
        blocks_parsed=parsed_blocks,
        window_utc=[
            datetime.fromtimestamp(t0, UTC).isoformat(),
            datetime.fromtimestamp(t1, UTC).isoformat(),
        ],
        bbox=list(bbox),
        reports=int(len(ais)),
        vessels=int(ais.mmsi.nunique()) if len(ais) else 0,
    )
    return ais, receipt
