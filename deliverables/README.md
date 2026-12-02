# Submission: report, decks and zip

Deadline: **2 December 2026, 23:59 Paris time**, one `.zip` per group. A late submission loses 2 points per started day.

## What is ready

| Deliverable | File | Source |
|---|---|---|
| Report: research paper, body pp. 1–10, references p. 11, supplementary pp. 12–17 | `out/report.pdf` | `paper/main.tex`, `paper/sections/`, `paper/supplementary/`, `paper/references.bib`; figures from `paper/scripts/make_figures.py` |
| Compliance audit and traceability | `paper/COMPLIANCE.md` | — |
| Sales deck, 9 slides | `out/sales_deck.pdf` | `slides/sales.html` |
| Quant deck, 9 slides | `out/quant_deck.pdf` | `slides/quant.html` |
| Code, data pins, frozen models, results | inside the zip, under `code/` | every git-tracked file, plus `data/processed/ml-pilot/v3/` models and results |
| Order of execution | `code/README.md`, section "Order of execution" | `README.md` |

The zip was checked from a fresh unzip:
- all 148 tests pass;
- `run.py --online detect` on the North Sea example reproduces the repository's 196 detections, using only the shipped models.

## What the group must still do

1. **Names and group number.** Replace the placeholders:
   - `Group [__]` and `[Member …]` in `paper/main.tex` (title block) and `[Name …]` in `paper/supplementary/supplement.tex` (contribution statement);
   - the same placeholders on the first slide of `slides/sales.html` and of `slides/quant.html`.
2. **Contribution statement** (supplementary material): who did what, then sign. Typed names are fine unless the instructor asks for handwritten signatures.
3. **Use of AI tools** (supplementary material): confirm or correct the tools, tasks, prompts and checks. It is a draft written from this project's history.
4. **Rebuild** after editing (needs tectonic and Google Chrome):
   ```sh
   python deliverables/build.py              # report.pdf (LaTeX paper) and both decks
   python deliverables/make_submission.py --group 7   # writes out/shadow_ship_spotter_group_7.zip
   ```
5. **Rehearse the timing:** 7.5 minutes per deck, all five members speaking. A possible split:
   - sales: slides 1–3, then 4–6, then 7–9;
   - quant: slides 1–4, then 5–9.
6. **Upload the zip before 23:59.** Open it once to check that the three PDFs are at the top level.

## Notes

- The course's own PDFs (`docs/edhec_project_grading_and_goal/`) are left out of the zip.
- Numbers quoted in the report and decks come from `docs/public_test.md` and `docs/model_drivers_and_uncertainty.md`. The 30-seconds-per-alert figure on sales slide 5 is an illustrative assumption and is labelled as one.
- The paper's figures are regenerated with `uv run --locked --extra ml python deliverables/paper/scripts/make_figures.py` (cached artefacts only; no retraining).
- Read `paper/COMPLIANCE.md` before submitting: it lists the requirements that cannot be verified from the repository, including the written record of the 15-feature confirmation.
