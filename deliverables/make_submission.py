"""Build the single submission zip.

    python deliverables/make_submission.py              # shadow_ship_spotter.zip
    python deliverables/make_submission.py --group 7    # shadow_ship_spotter_group_7.zip

Contents:
- report.pdf, sales_deck.pdf, quant_deck.pdf at the top level (from deliverables/out/);
- the code, tests, docs and data pins: every file tracked by git, except the course's own PDFs;
- the frozen models and the test results under data/processed/ml-pilot/v3/, so the tests, the
  application and `run.py detect` work without the login-gated xView3 labels.

Never included: .env and other secrets, data/raw/, node_modules/, the frontend build. The script
stops if any value from .env appears in a file it would include.
"""

from __future__ import annotations

import argparse
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PDFS = ("report.pdf", "sales_deck.pdf", "quant_deck.pdf")
SHIPPED = [
    "data/processed/ml-pilot/v3/candidate-grd/frozen-contrast.json",
    "data/processed/ml-pilot/v3/candidate-grd/frozen-v3_many_acquisitions.json",
    "data/processed/ml-pilot/v3/candidate-grd/summary.json",
    "data/processed/ml-pilot/v3/chip-ranker/frozen-chip.json",
    "data/processed/ml-pilot/v3/chip-ranker/chip_cnn.pt",
    "data/processed/ml-pilot/v3/chip-ranker/summary.json",
    "data/processed/ml-pilot/v3/chip-ranker/training_log.json",
    "data/processed/ml-pilot/v3/public-test/summary.json",
    "data/processed/ml-pilot/v3/public-test/curves.json",
    "data/processed/ml-pilot/v3/public-explain/bootstrap.json",
    "data/processed/ml-pilot/v3/public-explain/importance.json",
    "data/processed/ml-pilot/v3/public-explain/cnn_sensitivity.json",
]
# Course PDFs, third-party reference decks (not ours to redistribute) and build outputs
EXCLUDE_PREFIXES = (
    "docs/edhec_project_grading_and_goal/",
    "deliverables/inspo other/",
    "deliverables/guide/",
    "deliverables/out/",
)
NEVER = ("data/raw/", "node_modules/", "frontend/dist/")


def tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.splitlines()
    return [f for f in out if not f.startswith(EXCLUDE_PREFIXES) and (ROOT / f).is_file()]


def secrets() -> list[str]:
    env = ROOT / ".env"
    if not env.exists():
        return []
    values = []
    for line in env.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            v = line.split("=", 1)[1].strip().strip("'\"")
            if len(v) >= 12:
                values.append(v)
    return values


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", default="", help="optional group number, used in the zip name")
    a = ap.parse_args()
    out = ROOT / "deliverables" / "out"
    missing = [p for p in PDFS if not (out / p).exists()]
    if missing:
        raise SystemExit(f"build the documents first (python deliverables/build.py): {missing}")
    files = tracked() + [f for f in SHIPPED if (ROOT / f).is_file()]
    bad = [f for f in files if f.startswith(NEVER) or Path(f).name == ".env"]
    if bad:
        raise SystemExit(f"refusing to include {bad}")
    keys = secrets()
    for f in files:
        data = (ROOT / f).read_bytes()
        if any(k.encode() in data for k in keys):
            raise SystemExit(f"{f} contains a value from .env; not building the zip")
    stem = f"shadow_ship_spotter_group_{a.group}" if a.group else "shadow_ship_spotter"
    name = f"{stem}.zip"
    dest = out / name
    prefix = stem
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in PDFS:
            z.write(out / p, f"{prefix}/{p}")
        for f in sorted(set(files)):
            z.write(ROOT / f, f"{prefix}/code/{f}")
    size = dest.stat().st_size / 1e6
    print(f"wrote deliverables/out/{name}: {len(files) + len(PDFS)} files, {size:.1f} MB")
    print(f"  top level: {', '.join(PDFS)}, code/ (README.md explains the order of execution)")
    print(f"  frozen models and results shipped: {sum((ROOT / f).is_file() for f in SHIPPED)}")


if __name__ == "__main__":
    main()
