# Submission: report, decks and zip

Deadline: **2 December 2026, 23:59 Paris time**, one `.zip` per group. A late submission loses 2 points per started day.

## What is ready

| Deliverable | File | Source |
|---|---|---|
| Report: 8 pages, plus a 3-page appendix | `out/report.pdf` (Word copy for text edits: `out/report.docx`, without figures) | `report/report.md`, `report/style.css` |
| Sales deck, 9 slides | `out/sales_deck.pdf` | `slides/sales.html` |
| Quant deck, 9 slides | `out/quant_deck.pdf` | `slides/quant.html` |
| Code, data pins, frozen models, results | inside the zip, under `code/` | every git-tracked file, plus `data/processed/ml-pilot/v3/` models and results |
| Order of execution | `code/README.md`, section "Order of execution" | `README.md` |

The zip was checked from a fresh unzip:
- all 148 tests pass;
- `run.py --online detect` on the North Sea example reproduces the repository's 196 detections, using only the shipped models.

## What the group must still do

1. **Names and group number.** Replace the placeholders:
   - `Group [__]` and `[Member …]` in `report/report.md` (title block and Appendix D);
   - the same placeholders on the first slide of `slides/sales.html` and of `slides/quant.html`.
2. **Contribution statement** (report, Appendix D): who did what, then sign. Typed names are fine unless the instructor asks for handwritten signatures.
3. **Use of AI tools** (report, Appendix E): confirm or correct the tools, tasks, prompts and checks. It is a draft written from this project's history.
4. **Rebuild** after editing (needs pandoc and Google Chrome):
   ```sh
   python deliverables/build.py              # report.pdf, report.docx, both decks
   python deliverables/make_submission.py --group 7   # writes out/shadow_ship_spotter_group_7.zip
   ```
5. **Rehearse the timing:** 7.5 minutes per deck, all five members speaking. A possible split:
   - sales: slides 1–3, then 4–6, then 7–9;
   - quant: slides 1–4, then 5–9.
6. **Upload the zip before 23:59.** Open it once to check that the three PDFs are at the top level.

## Notes

- The course's own PDFs (`docs/edhec_project_grading_and_goal/`) are left out of the zip.
- Numbers quoted in the report and decks come from `docs/public_test.md` and `docs/model_drivers_and_uncertainty.md`. The 30-seconds-per-alert figure on sales slide 5 is an illustrative assumption and is labelled as one.
- If you edit the Word copy instead of `report.md`, the figures must be added back by hand. Editing `report.md` and rebuilding is safer.
