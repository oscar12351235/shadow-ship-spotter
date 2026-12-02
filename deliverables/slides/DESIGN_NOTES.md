# Slide decks: design notes

The two decks were rebuilt from scratch in LaTeX Beamer in December 2026. The previous HTML decks (`sales.html`, `quant.html`, `deck.css`) remain in git history (commit `e53810f`).

## Sources and build

| File | Role |
|---|---|
| `beamerthemesss.sty` | Shared theme: palette, typography, title and footer, equation panels, captions, inline legend marks |
| `quant.tex` | Quantitative deck: 13 slides, plus 6 supplementary slides after a divider |
| `sales.tex` | Client deck: 11 slides, no equations (the brief requires none) |
| `scripts/make_slide_figures.py` | Every figure, recomposed for 16:9 from the report's cached artefacts (no retraining) |
| `figures/` | Generated figures (vector PDF for plots, PNG for radar imagery) |

Build: `python deliverables/build.py slides`, which needs tectonic. The app screenshots come from `docs/figures/`.

## Visual references

- **BESS dispatch deck (local PDF).** Source of the navy/teal palette, section labels above slide titles, equation panels beside figures, and finding-led result slides. Its dense full-width header bars were not reproduced.
- **DeepMind, Learning to Discover (T. Green, 2022; local PDF).** Source of the serif titles on a white ground, large single figures and the architecture diagram built from real data rather than icons.
- **Harvard CGA, MOSAIKS (2023; local PDF; the SharePoint link returned HTTP 403).** Source of the pipeline drawn with real image patches, and of maps and imagery shown large, with a brief explanation.

## Design system

- **Typography.**
  - Titles: Source Serif.
  - Body: Source Sans.
  - Mathematics: newtx.
  - Figures: Source Sans, so that labels match the text.
- **Palette, used semantically and identically in every figure and slide.**

  | Colour | Hex | Meaning |
  |---|---|---|
  | Navy | `#0E2A47` | Final model (CNN + GBDT blend), titles |
  | Steel blue | `#86A9D2` | GBDT |
  | Teal | `#167F86` | CNN alone, structure |
  | Stone | `#9A968E` | Benchmark, insufficient AIS |
  | Ocean blue | `#2F80D8` | AIS-matched detections and AIS data |
  | Vermilion | `#E4572E` | Unmatched detections; the only warm accent |
  | Ochre | `#D9A441` | Fixed structures |

- **Slide titles.**
  - Every title fits on one line.
  - Titles state either the subject or a finding supported by the results, for example "Recall at the review budget rises from 25.4% to 61.1%".
- **Layouts follow the content.** Among them:
  - an image-led title;
  - two-column analysis slides;
  - an equation panel beside a figure;
  - a proportional partition bar;
  - a pipeline diagram built from the actual radar crop and CNN input channels;
  - an annotated screenshot of the application;
  - comparison tables.
- **Deliberately avoided:**
  - rounded cards and icons;
  - gradients and stock imagery;
  - three-box grids;
  - summary boxes on every slide.

## Editorial changes

- **Wording.** Titles and text were rewritten in plain declarative language, without rhetorical contrasts or slogans.
- **Numbers.** Every number is taken from the report or from `deliverables/paper/figures/experiments.json`.
- **Sales deck:**
  - Uses "contact" and "ship" in place of technical vocabulary.
  - Distinguishes an unmatched contact from proof of illegal activity.
  - Labels the 30-seconds-per-alert figure as an assumption.
- **Quant deck:**
  - Follows the brief's order: data and leakage, methods and hyper-parameters, evaluation and benchmark, weaknesses.
  - Adds the AIS correlation results and the comparative assessment.
  - Moves secondary material to the supplementary slides: features, regions, alert composition, persistence, coverage and the platform.
- **Comparisons.**
  - Results reported by other studies are not presented as comparable with ours.
  - Global Fishing Watch is stated to remain the reference for global detection.
