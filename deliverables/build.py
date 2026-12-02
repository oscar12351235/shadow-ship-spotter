"""Build the submission documents: report (PDF and Word) and the two slide decks (PDF).

    python deliverables/build.py            # everything
    python deliverables/build.py report     # report only
    python deliverables/build.py slides     # slides only

Needs pandoc and Google Chrome (headless printing). Sources:
- deliverables/report/report.md + style.css  ->  deliverables/out/report.pdf, report.docx
- deliverables/slides/sales.html, quant.html ->  deliverables/out/sales_deck.pdf, quant_deck.pdf
Edit the sources and rerun; figures come from docs/figures.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
CHROME = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
]


def chrome() -> str:
    for c in CHROME:
        if c and Path(c).exists():
            return c
    raise SystemExit("Google Chrome or Chromium is needed to print PDFs")


def print_pdf(html: Path, pdf: Path) -> None:
    subprocess.run(
        [
            chrome(),
            "--headless=new",
            "--disable-gpu",
            "--no-pdf-header-footer",
            "--virtual-time-budget=5000",
            f"--print-to-pdf={pdf}",
            html.as_uri(),
        ],
        check=True,
        capture_output=True,
    )
    print(f"wrote {pdf.relative_to(HERE.parent)}")


def report() -> None:
    src = HERE / "report"
    html = OUT / "report.html"
    subprocess.run(
        [
            "pandoc",
            "report.md",
            "--standalone",
            "--css=style.css",
            "--embed-resources",
            "--resource-path=.",
            "-o",
            str(html),
        ],
        cwd=src,
        check=True,
    )
    print_pdf(html, OUT / "report.pdf")
    subprocess.run(
        ["pandoc", "report.md", "--resource-path=.", "-o", str(OUT / "report.docx")],
        cwd=src,
        check=True,
    )
    print("wrote deliverables/out/report.docx (editable copy; the PDF is the deliverable)")


def slides() -> None:
    for name in ("sales", "quant"):
        print_pdf(HERE / "slides" / f"{name}.html", OUT / f"{name}_deck.pdf")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    what = sys.argv[1:] or ["report", "slides"]
    if "report" in what:
        report()
    if "slides" in what:
        slides()
