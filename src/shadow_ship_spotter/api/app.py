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
- ``GET  /ais?scene=...&bbox=...&source=danish``: AIS positions around the overpass in the
  provider-neutral contract, for the layer shown before "Reveal".
- ``GET  /context/gfw-events?bbox=...&start=...&end=...``: GFW AIS-derived events (context only).
- ``GET  /context/gfw-presence?bbox=...&start=...&end=...``: GFW hourly AIS presence (context).
- ``GET  /context/gfw-status``: which GFW features answer now.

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
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from ..data.contracts import Bounds, Interval, SourceError, sensing_interval
from ..data.download import file_hash
from ..paths import DATA_DIR, REPO_ROOT

RESULTS = "processed/detections/api"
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
    ais: Literal["none", "danish"] = "none"
    chips: bool = True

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
    # "radar-v1": results include the radar image; older cached results are recomputed.
    payload = [item, [round(v, 6) for v in req.bbox], req.ais, req.chips, model, "radar-v1"]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()[:16]


def danish_ais(data: Path, scene: str, bbox) -> Path | None:
    """Danish AIS around the overpass, in the provider-neutral contract (cached Parquet)."""
    from ..ml import reveal

    if scene.count("_") != 8:
        return None  # an item id lacks the full product name with its sensing times
    interval = sensing_interval(scene)
    day = interval.start.date().isoformat()
    if day not in DANISH_DAYS or not (data / DANISH_DAYS[day][0]).exists():
        return None
    path, digest = DANISH_DAYS[day]
    key = hashlib.sha256(json.dumps([scene, list(bbox)]).encode()).hexdigest()[:16]
    dest = data / AIS_CACHE / f"{key}.parquet"
    if not dest.exists():
        mid = (interval.start.timestamp() + interval.end.timestamp()) / 2
        w, s, e, n = bbox
        ais = reveal.read_ais(
            data,
            (w - 0.2, s - 0.2, e + 0.2, n + 0.2),
            mid - reveal.HALF_WINDOW_S,
            mid + reveal.HALF_WINDOW_S,
            path,
            digest,
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        ais.to_parquet(dest, index=False)
    return dest


class Jobs:
    """One worker; identical requests share one job; results persist on disk."""

    def __init__(self, data: Path, online: bool, detect_fn: Callable[..., dict]):
        self.data, self.online, self.detect_fn = data, online, detect_fn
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
            if req.ais == "danish":
                progress("reading Danish AIS")
                ais = danish_ais(self.data, req.scene, req.bbox)
                if ais is None:
                    raise ValueError("no Danish AIS day file covers this acquisition")
            result = self.detect_fn(
                self.data,
                req.scene,
                req.bbox,
                ais=ais,
                online=self.online,
                with_chips=req.chips,
                progress=progress,
                radar_png=self.radar_path(job.key),
            )
            if result.get("metadata", {}).get("radar_overlay"):
                result["metadata"]["radar_overlay"]["url"] = f"/api/detections/{job.key}/radar.png"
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
    jobs = Jobs(data, online, detect_fn or detect)
    find = discover_fn or discover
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

    @app.get("/api/ais")
    def ais(
        scene: Annotated[str, Query(pattern=SCENE_PATTERN)],
        bbox: Annotated[str, Query()],
        source: Literal["danish"] = "danish",
    ) -> dict:
        import pandas as pd

        box_ = parse_bbox(bbox)
        path = danish_ais(data, scene, box_)
        if path is None:
            return dict(
                available=False,
                source=source,
                positions=[],
                message="No AIS source for this acquisition: insufficient AIS information.",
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
