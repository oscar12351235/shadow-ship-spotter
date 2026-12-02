"""Data workflows. The default only reads the selected checkout and its pinned assets."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import Counter
from datetime import date
from importlib.util import find_spec
from pathlib import Path

from pydantic import ValidationError

from .data.catalog import bounds, discover
from .data.compatibility import Product
from .data.contracts import Interval, Policy, RasterRequest, SourceError, State, Window
from .data.imagery import RasterResolver
from .data.study import StudyRequest, prepare, raster_summary
from .data.training import LABEL_PRODUCTS, TrainingSet
from .paths import DATA_DIR


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Shadow Ship Spotter research data")
    parser.add_argument("--data", type=Path, default=DATA_DIR, help="data root")
    parser.add_argument("--config", type=Path, help="defaults to DATA/loading.toml")
    parser.add_argument(
        "--online",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="enable network reads for the selected command, including pinned pilot inputs",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    pilot = commands.add_parser("pilot", help="run an offline xView3 ML experiment")
    pilot.add_argument(
        "stage",
        choices=(
            "lagos",
            "classifiers",
            "candidates",
            "candidate-rtc",
            "candidate-review",
            "candidate-grd",
            "grd-alignment",
            "reveal-north-sea",
            "chip-ranker",
            "public-test",
            "public-explain",
        ),
    )
    pilot.add_argument("--output", type=Path, help="new directory for the completed run")
    train = commands.add_parser("training", help="inspect a pinned sample and the partition counts")
    train.add_argument("family", choices=("gfw-tiles", "xview3", "ssdd"))
    train.add_argument("--manifest", type=Path)
    train.add_argument(
        "--product",
        type=Product,
        choices=sorted({p for products in LABEL_PRODUCTS.values() for p in products}),
        help="annotation product (xView3 defaults to manually reviewed rows)",
    )
    train.add_argument("--split", choices=("train", "validation", "test", "benchmark"))
    train.add_argument("--id", help="choose a sample ID within the selected partition")
    cat = commands.add_parser(
        "scenes", help="list actual acquisitions intersecting the date and area"
    )
    app = commands.add_parser(
        "study", help="inspect acquisition inputs and coverage for a map request"
    )
    for cmd in (cat, app):
        cmd.add_argument("--date", required=True, type=date.fromisoformat)
        cmd.add_argument(
            "--bbox",
            nargs=4,
            type=float,
            metavar=("W", "S", "E", "N"),
            help="viewport, WGS84 longitude/latitude",
        )
        cmd.add_argument(
            "--zone",
            nargs=4,
            type=float,
            metavar=("W", "S", "E", "N"),
            help="explicit zone overrides viewport",
        )
    det = commands.add_parser(
        "detect", help="score one Sentinel-1 GRD product over a WGS84 box; write GeoJSON"
    )
    det.add_argument("--scene", required=True, help="ESA product name or Planetary Computer id")
    det.add_argument("--bbox", nargs=4, type=float, required=True, metavar=("W", "S", "E", "N"))
    det.add_argument("--model", type=Path, help="frozen ranker JSON (default: chip, else v3)")
    det.add_argument(
        "--ais",
        type=Path,
        help="CSV/Parquet with mmsi, t (UTC epoch s) or time (ISO), lon, lat[, sog_kn, cog_deg]",
    )
    det.add_argument("--no-chips", action="store_true", help="omit radar patches")
    det.add_argument("--output", type=Path, help="GeoJSON path (default under processed/)")
    srv = commands.add_parser("serve", help="run the HTTP backend for the map application")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8000)
    raster = commands.add_parser("window", help="read pixels on a named product's native grid")
    for cmd in (raster, app):
        cmd.add_argument("--scene", required=True, help="complete ESA product name")
        cmd.add_argument("--product", required=True, choices=("xview3-db-10m", "s1-grd-dn"))
    raster.add_argument(
        "--window", nargs=4, required=True, type=int, metavar=("COL", "ROW", "W", "H")
    )
    raster.add_argument("--bands", nargs="+", choices=("VV", "VH"), default=["VV", "VH"])
    raster.add_argument(
        "--pixel-only", action="store_true", help="allow unlocated native-grid crops"
    )
    a = parser.parse_args(argv)
    if a.command in ("scenes", "study") and not (a.zone or a.bbox):
        parser.error("supply --zone or --bbox")
    try:
        if a.command == "pilot":
            if (
                a.stage
                in (
                    "candidates",
                    "candidate-rtc",
                    "candidate-grd",
                    "grd-alignment",
                    "reveal-north-sea",
                    "chip-ranker",
                    "public-test",
                    "public-explain",
                )
                and find_spec("sklearn") is None
            ):
                raise ValueError("Install the ML extra with uv sync --extra ml")
            version = {"lagos": "v1", "classifiers": "v1"}.get(
                a.stage,
                "v3" if any(k in a.stage for k in ("grd", "reveal", "chip", "public")) else "v2",
            )
            dest = a.output or a.data / "processed/ml-pilot" / version / a.stage
            if dest.exists():
                raise ValueError(f"{dest} already exists. Use --output for a new run.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                work = Path(tmp) / "run"
                work.mkdir()
                if a.stage == "lagos":
                    from .ml.cfar import run as detect

                    summary = detect(a.data, work)
                elif a.stage == "candidate-rtc":
                    from .ml.rtc_review import run as rtc_study

                    summary = rtc_study(a.data, work, bool(a.online))
                elif a.stage == "candidate-review":
                    from .ml.candidate_review import make_review

                    baseline = a.data / "processed/ml-pilot/v1/lagos"
                    make_review(a.data, baseline, work / "patches")
                    summary = {"sample": "24 unassociated candidates and 8 excluded vessel centres"}
                elif a.stage == "public-test":
                    from .ml.public_test import run as public_test

                    result = public_test(a.data, work, bool(a.online))
                    shown = (
                        "found",
                        "reviewed_vessels",
                        "recall_all",
                        "additional_reviews_per_100km2",
                    )
                    summary = {
                        "acquisitions": result["acquisitions"],
                        "label_placement": result["label_placement"],
                        "all": {
                            m: {q: {k: r[q][k] for k in shown} for q in ("recall", "budget")}
                            for m, r in result["results"]["all"].items()
                        },
                    }
                elif a.stage == "public-explain":
                    from .ml.explain import run as explain

                    result = explain(a.data, work)
                    boot = result["bootstrap"]["metrics"]
                    summary = {
                        "acquisitions": result["bootstrap"]["acquisitions"],
                        "recall_at_5_alerts": {m: boot[m]["recall_at_5_alerts"] for m in boot},
                        "alerts_at_85_recall": {m: boot[m]["alerts_at_85_recall"] for m in boot},
                        "v3_groups": {
                            g: r["recall_at_5_alerts_drop"]
                            for g, r in result["importance"]["v3"]["groups"].items()
                        },
                        "chip_blend": result["importance"]["chip_blend"]["components"],
                        "cnn_ablation": result["cnn"]["ablation"],
                    }
                elif a.stage == "chip-ranker":
                    from .ml.chip_ranker import run as chip_ranker

                    result = chip_ranker(a.data, work, bool(a.online))
                    keys = ("recall_all", "additional_reviews_per_100km2")
                    summary = {
                        split: {
                            m: {
                                q: {k: result["summary"][split][m][q][k] for k in keys}
                                for q in ("recall", "budget")
                            }
                            for m in ("v3", "chip", "cnn_alone")
                        }
                        for split in ("validation", "test", "evaluated")
                    }
                    summary["epoch"] = result["epoch"]
                elif a.stage == "reveal-north-sea":
                    from .ml.reveal import run as reveal

                    full = reveal(a.data, work, bool(a.online))
                    summary = {k: full[k] for k in ("detections", "ais", "doppler_check")}
                elif a.stage == "grd-alignment":
                    from .ml.grd_review import alignment_headline, run_alignment

                    summary = alignment_headline(run_alignment(a.data, work, bool(a.online)))
                elif a.stage == "candidate-grd":
                    from .ml.grd_review import headline
                    from .ml.grd_review import run as grd_study

                    summary = headline(grd_study(a.data, work, bool(a.online)))
                elif a.stage == "candidates":
                    from .ml.candidates import run as candidates

                    summary = candidates(a.data, work, bool(a.online))
                else:
                    from .ml.classifiers import run as compare

                    summary = compare(a.data, work)
                work.rename(dest)
            print(json.dumps({"output": str(dest), "summary": summary}, indent=2, allow_nan=False))
            return 0
        if a.command == "serve":
            if find_spec("fastapi") is None or find_spec("uvicorn") is None:
                raise ValueError("Install the API extra with uv sync --extra ml --extra api")
            import uvicorn

            from .api.app import create_app

            uvicorn.run(create_app(a.data, online=bool(a.online)), host=a.host, port=a.port)
            return 0
        if a.command == "detect":
            from .ml.inference import default_output, write
            from .ml.inference import detect as detect_area

            result = detect_area(
                a.data,
                a.scene,
                tuple(a.bbox),
                model=a.model,
                ais=a.ais,
                online=bool(a.online),
                with_chips=not a.no_chips,
            )
            dest = write(result, a.output or default_output(a.data, a.scene, a.bbox))
            meta = result["metadata"]
            print(
                json.dumps(
                    {k: meta.get(k) for k in ("state", "scene", "aoi_coverage_fraction", "counts")}
                    | {"output": str(dest), "gfw_reference": meta.get("gfw_reference")},
                    indent=2,
                )
            )
            return 0
        policy = Policy.read(a.config or a.data / "loading.toml")
        if a.online is not None:
            policy = policy.model_copy(update={"online": a.online})
        if a.command == "training":
            with TrainingSet(a.data, a.family, a.manifest, product=a.product) as ds:
                selected = next((e for e in ds.examples(a.split) if not a.id or e.id == a.id), None)
                if selected is None:
                    raise SourceError(State.EMPTY, "no sample for the selected id/partition")
                sample = ds.read(selected.id)
                out = dict(
                    state=State.COMPLETE,
                    family=a.family,
                    splits=dict(Counter(e.split for e in ds.examples())),
                    example=selected.model_dump(mode="json"),
                    shape=sample.pixels.shape,
                    valid_values=int(sample.pixels.count()),
                    dtype=str(sample.pixels.dtype),
                    channels=sample.channels,
                    manifest_sha256=sample.manifest_sha256,
                    origins=[p.model_dump(mode="json") for p in sample.origins],
                )
        elif a.command == "window":
            x, y, w, h = a.window
            req = RasterRequest(
                scene=a.scene,
                product=a.product,
                bands=tuple(a.bands),
                window=Window(col=x, row=y, width=w, height=h),
                georeferenced=not a.pixel_only,
            )
            out = raster_summary(RasterResolver.local(a.data, policy).resolve(req))
        elif a.command == "scenes":
            out = discover(
                a.data, bounds(tuple(a.zone or a.bbox)), Interval.day(a.date), online=policy.online
            ).model_dump(mode="json")
        else:
            q = StudyRequest(
                day=a.date,
                viewport=bounds(tuple(a.bbox)) if a.bbox else None,
                zone=bounds(tuple(a.zone)) if a.zone else None,
                scene=a.scene,
                product=a.product,
            )
            out = prepare(a.data, policy, q)
        print(json.dumps(out, indent=2, allow_nan=False))
        return 0 if out["state"] in (State.COMPLETE, State.EMPTY) else 1
    except SourceError as exc:
        print(json.dumps({"state": exc.state, "reason": str(exc)}), file=sys.stderr)
    except (OSError, ValueError, ValidationError) as exc:
        print(f"Data configuration/input error: {exc}", file=sys.stderr)
    return 2
