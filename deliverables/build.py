"""Build the submission documents: the report and the two slide decks, all LaTeX, as PDF.

    python deliverables/build.py            # everything
    python deliverables/build.py report     # report only
    python deliverables/build.py slides     # slides only
    python deliverables/build.py guide      # the team's internal guide (not submitted)

Needs tectonic (brew install tectonic). Sources:
- deliverables/paper/main.tex (+ sections/, supplementary/, references.bib, figures/)
  ->  deliverables/out/report.pdf; figures: deliverables/paper/scripts/make_figures.py
- deliverables/slides/sales.tex, quant.tex (Beamer, shared theme beamerthemesss.sty)
  ->  deliverables/out/sales_deck.pdf, quant_deck.pdf; figures: slides/scripts/make_slide_figures.py
Edit the sources and rerun.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"


def compile_tex(folder: Path, name: str, target: Path) -> None:
    tectonic = shutil.which("tectonic")
    if not tectonic:
        raise SystemExit("tectonic is needed to compile the LaTeX sources (brew install tectonic)")
    subprocess.run(
        [tectonic, "-X", "compile", f"{name}.tex", "--outdir", "."], cwd=folder, check=True
    )
    shutil.copy(folder / f"{name}.pdf", target)
    source = (folder / f"{name}.tex").relative_to(HERE.parent)
    print(f"wrote {target.relative_to(HERE.parent)} (from {source})")


def report() -> None:
    """The research-paper report: LaTeX in deliverables/paper."""
    compile_tex(HERE / "paper", "main", OUT / "report.pdf")


def slides() -> None:
    """The client (sales) and quantitative decks: Beamer in deliverables/slides."""
    for name in ("sales", "quant"):
        compile_tex(HERE / "slides", name, OUT / f"{name}_deck.pdf")


def guide() -> None:
    """The team's internal guide (deliverables/guide), kept out of the submission zip."""
    compile_tex(HERE / "guide", "team_guide", OUT / "team_guide.pdf")
    compile_tex(HERE / "guide", "presentation_guide", OUT / "presentation_guide.pdf")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    what = sys.argv[1:] or ["report", "slides", "guide"]
    if "report" in what:
        report()
    if "slides" in what:
        slides()
    if "guide" in what:
        guide()
