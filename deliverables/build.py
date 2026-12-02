"""Build the submission documents: the report (LaTeX paper, PDF) and the two slide decks (PDF).

    python deliverables/build.py            # everything
    python deliverables/build.py report     # report only
    python deliverables/build.py slides     # slides only

Needs tectonic (LaTeX) for the report and Google Chrome (headless printing) for the slides. Sources:
- deliverables/paper/main.tex (+ sections/, supplementary/, references.bib, figures/)
  ->  deliverables/out/report.pdf; figures: deliverables/paper/scripts/make_figures.py
- deliverables/slides/sales.html, quant.html ->  deliverables/out/sales_deck.pdf, quant_deck.pdf
Edit the sources and rerun.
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
    """The research-paper report: LaTeX in deliverables/paper, compiled with tectonic."""
    paper = HERE / "paper"
    tectonic = shutil.which("tectonic")
    if not tectonic:
        raise SystemExit("tectonic is needed to compile the LaTeX report (brew install tectonic)")
    subprocess.run([tectonic, "-X", "compile", "main.tex", "--outdir", "."], cwd=paper, check=True)
    shutil.copy(paper / "main.pdf", OUT / "report.pdf")
    print("wrote deliverables/out/report.pdf (from deliverables/paper/main.tex)")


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
