# Compliance audit and traceability assessment

**Report audited:** `deliverables/paper/main.pdf`. The main body runs from p. 1 to p. 10; references are on p. 11; the supplementary material runs from p. 12 to p. 17.
**Date:** 2 December 2026.

**Sources of requirements located in the repository:**

- `docs/edhec_project_grading_and_goal/group_project (1).pdf` (the project brief);
- `docs/edhec_project_grading_and_goal/grading_sheet_template.pdf` (the grading sheet);
- the project's own planning documents, `context.md` §3 and `docs/chip_ranker.md`, which state a course expectation that the two modelling approaches be compared.

No email or other written correspondence from the instructor (Simon) was found in the repository. Requirements that are known only from what the group reports are marked as such below.

## 1. Requirements and status

### Verified requirements

| ID | Requirement | Source | Status | Evidence in the report or project |
|---|---|---|---|---|
| R1 | Product built on machine learning for a finance or economics use case | Brief, intro | **Met by framing** | §1.1: users are fisheries authorities, marine insurers, and banks' trade-finance and sanctions-compliance teams; the decision is which radar contacts to review. The group reports that the instructor accepted the use case (not documented in writing). |
| R2 | Dataset with at least 15 features before any feature engineering | Brief §1 | **Accepted by the instructor according to the group; not documented in writing** | See §2 below. |
| R3 | A clear economic question: who uses the prediction, and for which decision | Brief §1 | Met | §1.1 |
| R4 | If observations are ordered in time, the evaluation respects that order | Brief §1 | Met (not applicable as a time series) | §5.1: cross-sectional acquisitions, split by acquisition; the leakage controls are stated |
| R5 | Report point 1: the product, the user, the decision, what it replaces, the benchmark | Brief §2; grading (2 pts) | Met | §1.1 (benchmark: the contrast rule, under identical candidates and cut-off selection) |
| R6 | Report point 2: the data (source, period, unit of observation, descriptive statistics, preparation) | Brief §2 | Met | §3, Table 1, Fig. 1, Fig. 3, Supplementary Table S1 |
| R7 | Report point 3: the methods, why they were chosen, and their assumptions | Brief §2; grading (3 pts) | Met | §4 (Eqs. 1–11, assumptions stated for the GBDT, the CNN and the contrast rule), Supplementary Table S2 |
| R8 | Report point 4: evaluation out of sample, comparison with the benchmark | Brief §2; grading (3 pts) | Met | §5, §6.2, Table 2, Fig. 4; single frozen test on 131 acquisitions; scene bootstrap |
| R9 | Report point 5: results and limits (drivers, gain over the benchmark, what cannot be claimed) | Brief §2; grading (2 pts) | Met | §6.3 and Fig. 5 (drivers); §6.2 (gain); §8.2 and §8.4 (limits); §4.9 (non-claims) |
| R10 | Report: PDF of at most 10 pages plus appendix, with clear headings, and figures and tables supporting each conclusion | Brief §4 | **Met, with one caveat** | The body ends on p. 10. References (p. 11) and the supplement (pp. 12–17) are treated as the appendix. If references count towards the 10 pages, the body must lose about half a page. |
| R11 | Comparison of descriptors with a CNN on identical partitions | `context.md` §3, `docs/chip_ranker.md` (described as a course expectation; not in the brief) | Met | §5.2; Table 2 (GBDT against CNN alone); Fig. 4 |
| R12 | Code runs from start to end; README explains the order of execution | Brief §4 | Met | README "Order of execution". The submission zip was tested from a fresh unzip: 148 tests pass, and `detect` reproduces the North Sea result. |
| R13 | Data: the files, or a script that downloads them, sufficient to rerun the code | Brief §4 | Met, with one exception | Download is automated for Sentinel-1, WorldCover and AIS. The xView3 labels need a free account and cannot be redistributed (documented in the README and in Data and Code Availability). |
| R14 | Two slide decks as PDF (sales and quant), with no code on the slides; no equations in the sales deck | Brief §3, §4 | Met | `deliverables/out/sales_deck.pdf` (11 slides, no equations), `deliverables/out/quant_deck.pdf` (13 slides plus 6 supplementary), built from `deliverables/slides/*.tex`. Their figures agree with the paper (61.1% against 25.4%; 6.7×; 85.8%). |
| R15 | Contribution statement: one page in the appendix, signed by all five members | Brief §4 | **Drafted; signatures pending** | Supplementary "Contribution statement": responsibilities and shares per member; each member checks their line and signs |
| R16 | Use of AI tools: which tools, for which tasks, the main prompts, and how outputs were checked | Brief §4 | **Written from the project's history; to be confirmed** | Supplementary "Use of AI tools". It states that AI tools drafted the report and decks and wrote and ran the data-access, calibration, modelling and evaluation code, and that the group framed, decided, supplied data and reviewed. The group should add any part a member did without AI. |
| R17 | One zip, submitted by 2 Dec 2026 23:59 Paris time; late work loses 2 pts per started day | Brief §4 | Pending (group action) | `python deliverables/make_submission.py` |

### Requirements that cannot be verified from the repository

| ID | Requirement | Source | Status |
|---|---|---|---|
| U1 | Group of five students | Brief overview | Five names in the report and on both decks (no group number shown, at the group's choice) |
| U2 | Dataset not used in the course (slides, notebooks, exercises) | Brief §1 | Course materials are not in the repository |
| U3 | Registration with the instructor by 13 November 2026 | Brief §1 | No record in the repository |
| U4 | Presentation of 2 × 7.5 minutes with all members presenting, and every member able to answer questions | Brief §3; grading | Concerns delivery, not the documents |

## 2. The 15-feature requirement

The brief requires "at least 15 features, before any feature engineering". The project's inputs are as follows.

- **Raw observations.** Each observation is a Sentinel-1 acquisition: two co-registered backscatter channels (VV and VH) on a native radar grid.
  - Per candidate, the CNN receives a tensor of 5 × 32 × 32 values: 2 radar channels, 2 contrast channels derived from them, and 1 water mask. That is 2,048 raw radar values per patch.
  - The raw label tables contain 16 columns (`public.csv`) and 20 columns (`GRD_validation.csv`). Most of these are identifiers, positions and labels, not predictors.
- **Engineered features.** The GBDT uses 14 features computed from the radar pixels (Supplementary Table S1). These count as features after engineering, and there are fewer than 15.
- **Assessment.**
  - The requirement is satisfied only if raw image pixels (or the pixel channels) count as features before engineering.
  - The group reported on 2 December 2026 that the instructor confirmed the dataset is acceptable. That confirmation is not documented in writing in the repository.
  - The paper does not claim that the 14 engineered features satisfy the requirement.
  - **Recommendation:** keep a written record of the instructor's confirmation, and be ready to explain the distinction (raw pixel tensors against engineered features) during questions.

## 3. Traceability matrix

| Requirement | Report location | Figures and tables | Implementation and evidence |
|---|---|---|---|
| R1, R3, R5 (product, decision, benchmark) | §1, §1.1 | — | `ml/candidates.py` (contrast rule); frozen `frozen-contrast.json` |
| R6 (data) | §3.1–3.5 | Fig. 1, Table 1, Fig. 3, Table S1 | `data/splits/*.json` (pins); `ml/grd_review.py`; `ml/public_test.py` |
| R7 (methods and assumptions) | §4.1–4.9 | Fig. 2 (pipeline), Eqs. 1–11, Table S2 | `ml/candidate_priority.py` (GBDT), `ml/chip_ranker.py` (CNN, blend), `ml/grd.py` (calibration, geolocation), `ml/reveal.py` (AIS interpolation, Doppler correction, assignment) |
| R8 (evaluation, leakage, benchmark) | §5.1–5.5, §6.2 | Table 2, Fig. 4, Tables S3–S5 | `ml/public_test.py`; `ml/explain.py` (bootstrap); `deliverables/paper/figures/experiments.json` |
| R9 (drivers, gain, limits) | §6.3, §6.5, §8 | Fig. 5, Fig. 7, Table S6 | `ml/explain.py` (permutation importance, occlusion); `ml/evidence.py` (persistence, expected AIS rate) |
| R11 (descriptors against CNN) | §5.2, §6.2, §8.1 | Table 2, Fig. 4 | `frozen-v3_many_acquisitions.json` against the CNN alone (`chip_blend_000`) |
| R10 (format) | the whole document | all | `deliverables/paper/main.tex`, `sections/`, `supplementary/` |
| R12, R13 (reproducibility) | Data and Code Availability | — | README "Order of execution"; `deliverables/make_submission.py`; `deliverables/paper/scripts/make_figures.py` |
| R15, R16 (appendix statements) | Supplementary | — | To be completed by the group |
| Comparative assessment (requested by the group) | §7 | Table 3, Tables S7–S11 | Source verification log in Table S7 |

## 4. Literature and benchmark verification log

The sources were consulted on 2 December 2026.

**Read in full or in substance:**

- Park et al. 2020 (PMC full text);
- Paolo et al. 2024 (local PDF; the publisher page redirects to a login);
- the xView3-SAR NeurIPS 2022 paper;
- Wang et al. 2026, Remote Sensing 18(22):3942. Its full title begins "Dark Vessel Detection Agent: Evidence-Driven Screening and Verification Task Generation …";
- the xView3 first-place repository;
- the Copernicus notebook;
- sat_tracker;
- the GFW user guide;
- Skylight's platform page and help article;
- the OceanGuard repository and its `SYSTEM_DEEP_DIVE.md`;
- three presentations, with text extracted from the PDFs:
  - Kroodsma, NOAA VIIRS workshop, June 2022;
  - Girard, Skylight, DCoC/JA meeting, 28 November 2024;
  - Lehmann, Starboard, 16 November 2022.

**Metadata only:** Sørensen 2024, PhD thesis, DTU. The full-text PDF returned HTTP 403.

**Not accessible (HTTP 403 to automated access):** the Devpost pages for DarkWatch, OceanGuard AI, Know Your Vessel, Ghost Hunter, SAMUDRANETRA AI, Fishy, DarkFleet and Pelagos. No repositories were linked from accessible pages, except OceanGuard's.

- **What we did:** we recorded their capabilities as "not assessed" and did not describe them from memory.
- **To complete the review:** paste the page text, or connect the Chrome extension.

**Corrections made during verification:**

- The two presentation PDFs fetched from the NOAA and DCoC URLs had swapped file names in the fetch results. They were attributed by their extracted text.
- The title "Dark Vessel Detection Agent" is the first part of the full title of Wang et al. 2026.

## 5. Items requiring group action before submission

1. Each member checks and signs the contribution statement.
2. (No group number is shown in the report, at the group's choice.)
3. Confirm the AI-use statement.
4. Decide whether references count towards the 10-page limit; if they do, shorten the body by about half a page.
5. Rebuild and zip:
   ```sh
   python deliverables/build.py
   python deliverables/make_submission.py
   ```
   Then submit before 23:59 Paris time.
