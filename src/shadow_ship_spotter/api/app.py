"""HTTP backend for the map application: a thin layer over discovery and ``detect``.

Endpoints (all JSON, under ``/api``):

- ``GET  /health``: configured data directory, available models, AIS providers, GFW token.
- ``GET  /scenes?date=YYYY-MM-DD&bbox=W,S,E,N``: Sentinel-1 acquisitions intersecting the box
  that day, with coverage; ``detectable`` marks Planetary Computer GRD products.
- ``POST /detections`` ``{scene, bbox, ais}``: queue a detection job. Returns at once with a job,
  or with the cached result when the same request already ran.
- ``GET  /jobs/{id}``: state (queued, running, done, failed), current stage, result URL.
- ``GET  /detections/{key}``: the GeoJSON (``sss-detections/1``, see ``docs/inference.md``).
- ``GET  /detections/{key}/radar.png``: the box's VV radar image (bounds in the GeoJSON).
- ``GET  /detections/{key}/export.zip``: the observation as summary.md, CSV, GeoJSON, chips and
  radar image (a copy is kept under ``data/processed/exports/``).
- ``GET  /coverage?bbox=...&date=...&days=7``: Sentinel-1 acquisition days per grid cell over the
  view, and the footprints on the date, to plan a zone.
- ``GET  /context/ais-density?bbox=...&date=...``: GFW AIS presence on its 0.1° grid that day.
- ``GET  /ais?scene=...&bbox=...&source=danish``: AIS positions around the overpass in the
  provider-neutral contract, for the layer shown before "Reveal".
- ``GET  /context/gfw-events?bbox=...&start=...&end=...``: GFW AIS-derived events (context only).
- ``GET  /context/gfw-presence?bbox=...&start=...&end=...``: GFW hourly AIS presence (context).
- ``GET  /context/gfw-status``: which GFW features answer now.
- ``GET  /ais/sources?scene=...&bbox=...``: AIS sources for an acquisition (position or cell
  level); Danish AIS is offered for any day in Danish waters and read on demand.
- ``GET  /context/gfw-detections?kind=sar|sentinel2&bbox=...&start=...&end=...``: GFW's own
  satellite vessel detections (Sentinel-1 radar or Sentinel-2 optical), matched or not to AIS.

Detection runs one job at a time: a job is CPU- and memory-heavy and mostly waits on the window
download the first time. Results are cached on disk by product, box, AIS source and model digest.
"""

from __future__ import annotations

import hashlib
import json
import threading
import traceback
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator

from ..data.contracts import Bounds, Interval, SourceError, sensing_interval
from ..data.download import file_hash
from ..paths import DATA_DIR, REPO_ROOT

RESULTS = "processed/detections/api"
EXPORTS = "processed/exports"
AIS_CACHE = "processed/detections/api-ais"
# Danish Maritime Authority day files available locally, pinned by digest.
DANISH_DAYS = {
    "2020-09-28": (
        "raw/danish_ais/2020-09-28/aisdk-2020-09-28.csv.gz",
        "7d37db9d93a7c6018a422774801fcf2f2aaa903b346b695254e5b595974a0efd",
    )
}
SCENE_PATTERN = (
    r"^S1[ABCD]_IW_GRD[HM]_1S[DS][VH]_\d{8}T\d{6}_\d{8}T\d{6}_\d{6}_[0-9A-F]{6}(_[0-9A-F]{4})?$"
)
DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000"]
MAP_BUILD = REPO_ROOT / "frontend" / "dist"


def parse_bbox(text: str) -> tuple[float, float, float, float]:
    try:
        w, s, e, n = (float(v) for v in text.split(","))
        Bounds(west=w, south=s, east=e, north=n)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, f"bbox must be W,S,E,N in WGS84 degrees ({exc})") from None
    return w, s, e, n


class DetectRequest(BaseModel):
    scene: str = Field(pattern=SCENE_PATTERN, description="ESA product name or PC item id")
    bbox: tuple[float, float, float, float]
    ais: Literal["none", "danish", "gfw-presence"] = "none"
    chips: bool = True
    # Persistence against other passes, GFW's detections of the same pass, expected AIS share.
    evidence: bool = True

    @field_validator("bbox")
    @classmethod
    def valid_bbox(cls, v):
        w, s, e, n = v
        Bounds(west=w, south=s, east=e, north=n)
        return v


class Job(BaseModel):
    id: str
    key: str
    state: Literal["queued", "running", "done", "failed"]
    stage: str | None = None
    created_utc: str
    finished_utc: str | None = None
    result_url: str | None = None
    cached: bool = False
    error: str | None = None


def model_digest(data: Path) -> str:
    from ..ml.inference import DEFAULT_MODELS

    for m in DEFAULT_MODELS:
        if (data / m).is_file():
            return file_hash(data / m)
    return "no-model"


def request_key(req: DetectRequest, model: str) -> str:
    item = req.scene if req.scene.count("_") == 7 else req.scene.rsplit("_", 1)[0]
    # "evidence-v1": results include the radar image and the evidence beyond AIS; older cached
    # results are recomputed.
    payload = [
        item,
        [round(v, 6) for v in req.bbox],
        req.ais,
        req.chips,
        model,
        "evidence-v1" if req.evidence else "radar-v1",
    ]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()[:16]


def danish_ais(
    data: Path,
    scene: str,
    bbox,
    fetch: bool = False,
    progress: Callable[[str], None] | None = None,
) -> Path | None:
    """Danish AIS around the overpass, in the provider-neutral contract (cached Parquet).

    A pinned local day file is used when present. Otherwise, with ``fetch``, the day is streamed
    from the public archive (``data.danish_ais``); without it, only an earlier extract is returned.
    A JSON receipt beside the Parquet records where the positions came from.
    """
    from ..data import danish_ais as dma
    from ..ml import reveal

    if scene.count("_") != 8:
        return None  # an item id lacks the full product name with its sensing times
    interval = sensing_interval(scene)
    day = interval.start.date()
    key = hashlib.sha256(json.dumps([scene, list(bbox)]).encode()).hexdigest()[:16]
    dest = data / AIS_CACHE / f"{key}.parquet"
    if dest.exists():
        return dest
    mid = (interval.start.timestamp() + interval.end.timestamp()) / 2
    w, s, e, n = bbox
    around = (w - 0.2, s - 0.2, e + 0.2, n + 0.2)
    t0, t1 = mid - reveal.HALF_WINDOW_S, mid + reveal.HALF_WINDOW_S
    pinned = DANISH_DAYS.get(day.isoformat())
    if pinned and (data / pinned[0]).exists():
        ais = reveal.read_ais(data, around, t0, t1, *pinned)
        receipt: dict[str, Any] = dict(
            source="Danish Maritime Authority AIS archive (pinned local day file)",
            file=pinned[0],
            sha256=pinned[1],
            reports=int(len(ais)),
        )
    elif fetch and dma.covers(bbox, day):
        ais, receipt = dma.positions(day, around, t0, t1, progress)
    else:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    ais.to_parquet(dest, index=False)
    dest.with_suffix(".json").write_text(json.dumps(receipt, indent=2))
    return dest


def gfw_presence_near(scene: str, bbox) -> list[dict]:
    """GFW hourly AIS presence around the box on the acquisition day (and the day either side)."""
    from ..data import gfw

    day = sensing_interval(scene).start.date()
    w, s, e, n = bbox
    return gfw.presence(
        (w - 0.2, s - 0.2, e + 0.2, n + 0.2),
        (day - timedelta(days=1)).isoformat(),
        (day + timedelta(days=2)).isoformat(),
    )


def ais_sources(data: Path, scene: str, bbox, online: bool) -> list[dict]:
    """AIS sources that can apply to this acquisition and box, best first."""
    from ..config import get_secret, load_dotenv
    from ..data import danish_ais as dma

    out: list[dict] = []
    if scene.count("_") != 8:
        return out
    day = sensing_interval(scene).start.date()
    ready = danish_ais(data, scene, bbox) is not None
    if ready or (online and dma.covers(bbox, day)):
        out.append(
            dict(
                id="danish",
                label="Danish Maritime Authority",
                level="position",
                ready=ready,
                detail="Received AIS positions, interpolated to each pixel row; 300 m matching"
                + (
                    ""
                    if ready
                    else ". Read from the public archive when you reveal: part of a "
                    "0.6 GB day file, once"
                ),
            )
        )
    load_dotenv()
    if get_secret("GFW_API_ACCESS_TOKEN") and date(2017, 1, 1) <= day <= date.today() - timedelta(
        days=5
    ):
        out.append(
            dict(
                id="gfw-presence",
                label="Global Fishing Watch AIS presence",
                level="cell",
                ready=True,
                detail="Hourly 0.01° cells from satellite and terrestrial AIS, compared with "
                "detections at cell level (about 1 km, the overpass hour); no vessel identities",
            )
        )
    return out


REFERENCE_DAYS = 30
REFERENCE_PASSES = 2


def reference_scenes(find, data: Path, scene: str, bbox, online: bool) -> list[Any]:
    """Other Planetary Computer passes over the box within 30 days, most coverage first, then
    nearest in time, one per day: the passes the fixed-structure check compares against."""
    t = sensing_interval(scene).start
    w, s, e, n = bbox
    found = find(
        data,
        Bounds(west=w, south=s, east=e, north=n),
        Interval(start=t - timedelta(days=REFERENCE_DAYS), end=t + timedelta(days=REFERENCE_DAYS)),
        online=online,
    )
    hits = [
        h
        for h in found.hits
        if h.scene.origin.source == "pc" and h.scene.time.start.date() != t.date()
    ]
    hits.sort(
        key=lambda h: (
            -round((getattr(h, "aoi_fraction", None) or 0) * 4),
            abs((h.scene.time.start - t).total_seconds()),
        )
    )
    out, days = [], set()
    for h in hits:
        if h.scene.time.start.date() not in days:
            days.add(h.scene.time.start.date())
            out.append(h)
        if len(out) == REFERENCE_PASSES:
            break
    return out


class Jobs:
    """One worker; identical requests share one job; results persist on disk."""

    def __init__(
        self,
        data: Path,
        online: bool,
        detect_fn: Callable[..., dict],
        discover_fn: Callable[..., Any] | None = None,
    ):
        self.data, self.online, self.detect_fn = data, online, detect_fn
        self.discover_fn = discover_fn
        self.jobs: dict[str, Job] = {}
        self.by_key: dict[str, str] = {}
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="detect")

    def result_path(self, key: str) -> Path:
        return self.data / RESULTS / f"{key}.geojson"

    def radar_path(self, key: str) -> Path:
        return self.data / RESULTS / f"{key}.radar.png"

    def submit(self, req: DetectRequest) -> Job:
        key = request_key(req, model_digest(self.data))
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with self.lock:
            if key in self.by_key and self.jobs[self.by_key[key]].state in ("queued", "running"):
                return self.jobs[self.by_key[key]]
            job = Job(id=uuid.uuid4().hex[:12], key=key, state="queued", created_utc=now)
            if self.result_path(key).exists():
                job.state, job.cached, job.finished_utc = "done", True, now
                job.result_url = f"/api/detections/{key}"
            self.jobs[job.id] = job
            self.by_key[key] = job.id
        if job.state == "queued":
            self.pool.submit(self._run, job.id, req)
        return job

    def _run(self, job_id: str, req: DetectRequest) -> None:
        from ..ml.inference import write

        job = self.jobs[job_id]
        job.state = "running"

        def progress(stage: str) -> None:
            job.stage = stage

        try:
            ais = None
            presence = None
            if req.ais == "danish":
                progress("reading Danish AIS")
                ais = danish_ais(self.data, req.scene, req.bbox, self.online, progress)
                if ais is None:
                    raise ValueError(
                        "no Danish AIS for this acquisition: outside Danish waters, before March "
                        "2006, within the three-day publication delay, or the server is offline"
                    )
            elif req.ais == "gfw-presence":
                progress("reading GFW AIS presence")
                presence = gfw_presence_near(req.scene, req.bbox)
            result = self.detect_fn(
                self.data,
                req.scene,
                req.bbox,
                ais=ais,
                online=self.online,
                with_chips=req.chips,
                progress=progress,
                radar_png=self.radar_path(job.key),
                presence=presence,
            )
            if result.get("metadata", {}).get("radar_overlay"):
                result["metadata"]["radar_overlay"]["url"] = f"/api/detections/{job.key}/radar.png"
            if req.evidence and result.get("metadata", {}).get("state") != "no_imagery":
                self._evidence(req, result, progress)
            write(result, self.result_path(job.key))
            job.state, job.result_url = "done", f"/api/detections/{job.key}"
        except (SourceError, ValueError) as exc:
            job.state, job.error = "failed", str(exc)
        except Exception as exc:  # report, never crash the worker
            job.state = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            traceback.print_exc()
        finally:
            job.finished_utc = datetime.now(UTC).isoformat(timespec="seconds")

    def _reference(self, scene: str, bbox, progress: Callable[[str], None]) -> dict:
        """Another pass's detections over the same box (no AIS, no patches), cached."""
        from ..ml.inference import write

        req = DetectRequest(scene=scene, bbox=bbox, ais="none", chips=False, evidence=False)
        path = self.result_path(request_key(req, model_digest(self.data)))
        if path.exists():
            return json.loads(path.read_text())
        result = self.detect_fn(
            self.data,
            scene,
            tuple(bbox),
            ais=None,
            online=self.online,
            with_chips=False,
            progress=progress,
            radar_png=None,
            presence=None,
        )
        write(result, path)
        return result

    def _evidence(self, req: DetectRequest, result: dict, progress: Callable[[str], None]) -> None:
        """Persistence against other passes, GFW's detections of the same pass, and the AIS
        share to expect (``ml.evidence``). A failing step is recorded, never fatal."""
        from ..data import gfw
        from ..ml import evidence
        from ..ml.inference import cell_match_m

        meta = result["metadata"]
        errors: dict[str, str] = {}
        if not self.online or self.discover_fn is None:
            meta["evidence"] = dict(skipped="the server is offline")
            return
        acquired = datetime.fromisoformat(meta["acquisition_utc"][0])
        lat = (req.bbox[1] + req.bbox[3]) / 2
        try:
            progress("finding other passes for the fixed-structure check")
            refs = reference_scenes(self.discover_fn, self.data, req.scene, req.bbox, True)
            loaded = []
            for i, h in enumerate(refs, 1):
                tag = f"other pass {i} of {len(refs)} ({h.scene.time.start.date()})"

                def stage(text: str, tag: str = tag) -> None:
                    progress(f"{tag}: {text}")

                loaded.append(self._reference(h.scene.id, req.bbox, stage))
            evidence.persistence(
                result, [r for r in loaded if r["metadata"].get("state") != "no_imagery"]
            )
        except Exception as exc:  # noqa: BLE001 - recorded in the result
            errors["persistence"] = f"{type(exc).__name__}: {exc}"
        try:
            progress("reading GFW's detections of this pass")
            cells = gfw.detections("sar", req.bbox, *evidence.same_day(acquired))
            summary = evidence.gfw_corroboration(result, cells, cell_match_m(lat))
            if not cells and (datetime.now(UTC) - acquired).days < 6:
                summary["note"] = "GFW usually publishes a pass's detections 3 to 5 days later"
        except Exception as exc:  # noqa: BLE001
            errors["gfw_same_pass"] = f"{type(exc).__name__}: {exc}"
            meta["gfw_same_pass"] = dict(available=False)
        try:
            progress("estimating the AIS share to expect here")
            hist = [
                c
                for a, b in evidence.window_before(acquired)
                for c in gfw.detections("sar", req.bbox, a, b)
            ]
            w, s, e, n = req.bbox
            start = acquired - timedelta(days=evidence.EXPECTATION_DAYS)
            found = self.discover_fn(
                self.data,
                Bounds(west=w, south=s, east=e, north=n),
                Interval(start=start, end=acquired + timedelta(hours=1)),
                online=True,
            )
            passes = sorted({h.scene.time.start for h in found.hits})
            meta["ais_expectation"] = evidence.ais_expectation(
                hist, passes, acquired, evidence.EXPECTATION_DAYS
            )
        except Exception as exc:  # noqa: BLE001
            errors["ais_expectation"] = f"{type(exc).__name__}: {exc}"
        if errors:
            meta["evidence_errors"] = errors


def create_app(
    data: Path = DATA_DIR,
    online: bool = True,
    detect_fn: Callable[..., dict] | None = None,
    discover_fn: Callable[..., Any] | None = None,
    origins: list[str] | None = None,
    map_build: Path | None = MAP_BUILD,
) -> FastAPI:
    """``map_build``: the built React app (``npm run build``), served at ``/`` when present."""
    from ..data.catalog import discover
    from ..ml.inference import detect

    app = FastAPI(title="Shadow Ship Spotter API", version="1")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins or DEV_ORIGINS,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    find = discover_fn or discover
    jobs = Jobs(data, online, detect_fn or detect, find)
    app.state.jobs = jobs

    @app.get("/api/health")
    def health() -> dict:
        from ..config import get_secret, load_dotenv
        from ..ml.inference import DEFAULT_MODELS

        load_dotenv()
        return dict(
            status="ok",
            online=online,
            models=[m for m in DEFAULT_MODELS if (data / m).is_file()],
            ais_providers={
                "danish": sorted(d for d, (p, _) in DANISH_DAYS.items() if (data / p).exists())
            },
            gfw_token=bool(get_secret("GFW_API_ACCESS_TOKEN")),
        )

    @app.get("/api/scenes")
    def scenes(
        day: Annotated[date, Query(alias="date")],
        bbox: Annotated[str, Query()],
        end: Annotated[date | None, Query()] = None,
    ) -> dict:
        """Acquisitions on ``date`` (or from ``date`` to ``end`` inclusive, at most 31 days)."""
        w, s_, e, n = parse_bbox(bbox)
        last = end or day
        if last < day or (last - day).days > 31:
            raise HTTPException(422, "end must not precede date, and the range is at most 31 days")
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        stop = datetime(last.year, last.month, last.day, tzinfo=UTC) + timedelta(days=1)
        found = find(
            data,
            Bounds(west=w, south=s_, east=e, north=n),
            Interval(start=start, end=stop),
            online=online,
        )
        out = [
            dict(
                scene=h.scene.id,
                source=h.scene.origin.source,
                detectable=h.scene.origin.source == "pc",
                start_utc=h.scene.time.start.isoformat(),
                end_utc=h.scene.time.end.isoformat(),
                covers_bbox=h.covers_aoi,
                bbox_fraction=getattr(h, "aoi_fraction", None),
                footprint=getattr(h, "footprint", None),
            )
            for h in found.hits
        ]
        return dict(
            state=str(found.state),
            date=day.isoformat(),
            end=last.isoformat(),
            bbox=[w, s_, e, n],
            scenes=out,
            message=None if out else "No imagery available for this date and area.",
        )

    @app.post("/api/detections", status_code=202)
    def submit(req: DetectRequest) -> Job:
        return jobs.submit(req)

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> Job:
        if job_id not in jobs.jobs:
            raise HTTPException(404, "unknown job")
        return jobs.jobs[job_id]

    @app.get("/api/detections/{key}")
    def result(key: str) -> FileResponse:
        if not key.isalnum() or len(key) != 16:
            raise HTTPException(404, "unknown result")
        path = jobs.result_path(key)
        if not path.exists():
            raise HTTPException(404, "unknown result")
        return FileResponse(path, media_type="application/geo+json")

    @app.get("/api/detections/{key}/radar.png")
    def radar(key: str) -> FileResponse:
        if not key.isalnum() or len(key) != 16 or not jobs.radar_path(key).exists():
            raise HTTPException(404, "unknown radar image")
        return FileResponse(jobs.radar_path(key), media_type="image/png")

    @app.get("/api/detections/{key}/export.zip")
    def export(key: str) -> Response:
        from .export import observation_zip

        if not key.isalnum() or len(key) != 16 or not jobs.result_path(key).exists():
            raise HTTPException(404, "unknown result")
        result = json.loads(jobs.result_path(key).read_text())
        payload = observation_zip(result, key, jobs.radar_path(key))
        day = (result["metadata"].get("acquisition_utc") or ["undated"])[0][:10]
        name = f"observation-{day}-{key}.zip"
        # A copy stays in the repository's data folder, so the observation can be discussed later.
        copy = data / EXPORTS / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(payload)
        return Response(
            payload,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.get("/api/coverage")
    def coverage_view(
        bbox: Annotated[str, Query()],
        day: Annotated[date, Query(alias="date")],
        days: Annotated[int, Query(ge=0, le=15)] = 7,
    ) -> dict:
        from ..data.coverage import coverage

        try:
            return coverage(parse_bbox(bbox), day, days)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except SourceError as exc:
            raise HTTPException(502, f"catalogue unavailable: {exc}") from None

    @app.get("/api/context/ais-density")
    def ais_density(
        bbox: Annotated[str, Query()],
        day: Annotated[date, Query(alias="date")],
    ) -> dict:
        from ..data import gfw

        w, s, e, n = parse_bbox(bbox)
        if e - w > 30 or n - s > 30:
            raise HTTPException(422, "zoom in: AIS density is computed for views up to 30 degrees")
        try:
            out = gfw.presence_density(
                (w, s, e, n), day.isoformat(), (day + timedelta(days=1)).isoformat()
            )
        except SourceError as exc:
            raise HTTPException(502, f"GFW presence unavailable: {exc}") from None
        out["date"] = day.isoformat()
        out["note"] = (
            "GFW publishes AIS presence about five days late"
            if (date.today() - day).days < 6 and not out["cells"]
            else None
        )
        return out

    @app.get("/api/ais")
    def ais(
        scene: Annotated[str, Query(pattern=SCENE_PATTERN)],
        bbox: Annotated[str, Query()],
        source: Literal["danish"] = "danish",
    ) -> dict:
        import pandas as pd

        from ..data import danish_ais as dma

        box_ = parse_bbox(bbox)
        path = danish_ais(data, scene, box_)
        if path is None:
            later = (
                online
                and scene.count("_") == 8
                and dma.covers(box_, sensing_interval(scene).start.date())
            )
            return dict(
                available=False,
                fetch_on_reveal=later,
                source=source,
                positions=[],
                message=(
                    "Danish AIS for this day is read from the public archive when you reveal."
                    if later
                    else "No AIS source for this acquisition: insufficient AIS information."
                ),
            )
        frame = pd.read_parquet(path)
        cols = ["mmsi", "t", "lon", "lat", "sog_kn", "cog_deg", "name", "ship_type", "transponder"]
        frame = frame[[c for c in cols if c in frame]]
        records = json.loads(frame.to_json(orient="records"))
        return dict(available=True, source=source, reports=len(records), positions=records)

    @app.get("/api/context/gfw-events")
    def gfw_events(
        bbox: Annotated[str, Query()],
        start: Annotated[date, Query()],
        end: Annotated[date, Query()],
        kinds: str = "fishing,gaps",
    ) -> dict:
        from ..data import gfw

        box_ = parse_bbox(bbox)
        if end < start or (end - start).days > 31:
            raise HTTPException(422, "end must follow start, within 31 days")
        try:
            features = gfw.events(box_, start.isoformat(), end.isoformat(), tuple(kinds.split(",")))
        except SourceError as exc:
            raise HTTPException(502, f"GFW events unavailable: {exc}") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return dict(
            type="FeatureCollection",
            features=features,
            metadata=dict(
                source="Global Fishing Watch events API v3 (AIS-derived episodes)",
                caution="Event positions are representative points of multi-hour episodes, "
                "not AIS positions at the radar overpass.",
            ),
        )

    @app.get("/api/ais/sources")
    def sources(
        scene: Annotated[str, Query(pattern=SCENE_PATTERN)], bbox: Annotated[str, Query()]
    ) -> dict:
        return dict(scene=scene, sources=ais_sources(data, scene, parse_bbox(bbox), online))

    @app.get("/api/context/gfw-detections")
    def gfw_detections(
        kind: Literal["sar", "sentinel2"],
        bbox: Annotated[str, Query()],
        start: Annotated[date, Query()],
        end: Annotated[date, Query()],
    ) -> dict:
        from ..data import gfw

        box_ = parse_bbox(bbox)
        if end <= start or (end - start).days > 31:
            raise HTTPException(422, "end must follow start, within 31 days")
        try:
            features = gfw.detections(kind, box_, start.isoformat(), end.isoformat())
        except SourceError as exc:
            raise HTTPException(502, f"GFW detections unavailable: {exc}") from None
        return dict(
            type="FeatureCollection",
            features=features,
            metadata=dict(
                source=f"Global Fishing Watch: {gfw.DETECTION_DATASETS[kind][1]}",
                caution="GFW's own detections and AIS matching, per day and 0.01° cell; "
                "not this application's detections.",
            ),
        )

    @app.get("/api/context/gfw-presence")
    def gfw_presence(
        bbox: Annotated[str, Query()],
        start: Annotated[date, Query()],
        end: Annotated[date, Query()],
    ) -> dict:
        from ..data import gfw

        box_ = parse_bbox(bbox)
        if end <= start or (end - start).days > 7:
            raise HTTPException(422, "end must follow start, within 7 days")
        try:
            features = gfw.presence(box_, start.isoformat(), end.isoformat())
        except SourceError as exc:
            raise HTTPException(502, f"GFW presence unavailable: {exc}") from None
        return dict(
            type="FeatureCollection",
            features=features,
            metadata=dict(
                source="Global Fishing Watch 4Wings AIS presence (hourly, 0.01 degree, by flag)",
                caution="Where AIS was received and processed by GFW; absence of presence means "
                "no AIS was recorded, not that no vessel was there.",
            ),
        )

    @app.get("/api/context/gfw-status")
    def gfw_status() -> dict:
        from ..data import gfw

        return dict(
            presence=gfw.presence_status(),
            presence_by_vessel="paused by GFW (HTTP 404, 2026-12-01)",
            events="available",
            tracks="no public endpoint",
        )

    if map_build is not None and (map_build / "index.html").is_file():
        from fastapi.staticfiles import StaticFiles

        # Registered last, so every /api route above keeps priority.
        app.mount("/", StaticFiles(directory=map_build, html=True), name="map")
    else:

        @app.get("/")
        def root() -> dict:
            return dict(
                message="Shadow Ship Spotter API. The map is not built yet.",
                build_the_map="cd frontend && npm install && npm run build; restart the server",
                or_develop="cd frontend && npm run dev, then open http://localhost:5173",
                api_reference="/docs",
                health="/api/health",
            )

    return app


def app_from_env() -> FastAPI:
    """Entry point for ``uvicorn shadow_ship_spotter.api.app:app_from_env --factory``."""
    return create_app()
