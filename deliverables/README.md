# Submission: report, decks and zip

Deadline: **2 December 2026, 23:59 Paris time**, one `.zip` per group. A late submission loses 2 points per started day.

## What is ready

| Deliverable | File | Source |
|---|---|---|
| Report: research paper, body pp. 1–10, references p. 11, supplementary pp. 12–17 | `out/report.pdf` | `paper/main.tex`, `paper/sections/`, `paper/supplementary/`, `paper/references.bib`; figures from `paper/scripts/make_figures.py` |
| Compliance audit and traceability | `paper/COMPLIANCE.md` | — |
| Team guide (internal, **not** in the zip): how everything works, likely questions and answers | `out/team_guide.pdf` | `guide/team_guide.tex` |
| Presentation guide (internal, **not** in the zip): launching the app, demo links, speaking script for both decks, question routing, study plan | `out/presentation_guide.pdf` | `guide/presentation_guide.tex` |
| Client (sales) deck, 11 slides, no equations | `out/sales_deck.pdf` | `slides/sales.tex` (Beamer, theme `slides/beamerthemesss.sty`); figures from `slides/scripts/make_slide_figures.py` |
| Quant deck, 13 slides + 6 supplementary | `out/quant_deck.pdf` | `slides/quant.tex`; design notes in `slides/DESIGN_NOTES.md` |
| Code, data pins, frozen models, results | inside the zip, under `code/` | every git-tracked file, plus `data/processed/ml-pilot/v3/` models and results |
| Order of execution | `code/README.md`, section "Order of execution" | `README.md` |

The zip was checked from a fresh unzip:
- all 148 tests pass;
- `run.py --online detect` on the North Sea example reproduces the repository's 196 detections, using only the shipped models.

## What the group must still do

1. **Names** are in the report and on both decks; no group number is shown.
2. **Contribution statement** (supplementary material): each member checks their line, then signs. Typed names are fine unless the instructor asks for handwritten signatures.
3. **Use of AI tools** (supplementary material): check that it is accurate.
4. **Rebuild** after editing (needs tectonic only):
   ```sh
   python deliverables/build.py              # report.pdf (LaTeX paper) and both decks
   python deliverables/make_submission.py   # writes out/shadow_ship_spotter.zip (add --group N to name it by group)
   ```
5. **Rehearse the timing:** 7.5 minutes per deck, all five members speaking. Suggested split:
   - sales: David Kerz slides 1–4, Yoel Neddam 5–8, Viktor Ebinger 9–11;
   - quant: Oscar Bonnet slides 1–6, Clément Mattatia 7–11, Viktor Ebinger 12–13; supplementary slides are for questions only.
   Everyone reads `out/team_guide.pdf` before the presentation.
6. **Upload the zip before 23:59.** Open it once to check that the three PDFs are at the top level.

## Notes

- The course's own PDFs (`docs/edhec_project_grading_and_goal/`) are left out of the zip.
- Numbers quoted in the report and decks come from `docs/public_test.md` and `docs/model_drivers_and_uncertainty.md`. The 30-seconds-per-alert figure on sales slide 5 is an illustrative assumption and is labelled as one. Deck figures are regenerated with `uv run --locked --extra ml python deliverables/slides/scripts/make_slide_figures.py`.
- The paper's figures are regenerated with `uv run --locked --extra ml python deliverables/paper/scripts/make_figures.py` (cached artefacts only; no retraining).
- Read `paper/COMPLIANCE.md` before submitting: it lists the requirements that cannot be verified from the repository, including the written record of the 15-feature confirmation.
