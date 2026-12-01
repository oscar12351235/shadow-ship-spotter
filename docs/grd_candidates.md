# Candidate ranking on the application's own radar product

The South China Sea application reads Planetary Computer Sentinel-1 GRD: raw digital numbers in the satellite's radar geometry. Until now every candidate model trained on xView3's processed rasters (calibrated, terrain-corrected to UTM) or on Planetary Computer RTC. That raised two problems. The model never saw the product it will run on, and each partition had only one or two reviewed acquisitions.

SARFish republished the reviewed xView3 labels in the native GRD pixel grid (`GRD_validation.csv`). Planetary Computer serves the identical ESA products. Together they give reviewed training and test data on the deployment product, for dozens of acquisitions instead of three. This page covers the inputs and the checks that the labels, geolocation and calibration can be trusted (step 2). The ranking comparison (step 3) follows below.

## Inputs

- **Acquisitions.** Planetary Computer has 45 of the 50 reviewed xView3 validation acquisitions. Each is the identical ESA product, verified by its full name including the unique suffix. Five are absent from its catalogue (one test and four training acquisitions).
- **Windows.** We keep one 6144 × 6144 native window per acquisition (about 61 km per side, 3.3 GB in total). Each window sits where the label file has the most reviewed vessel centres, so it holds 4,268 of the 10,757 reviewed vessels in these 45 acquisitions.
- **Roles.** Every role comes from the existing pinned split rule in `training-v1.json`, unchanged: 29 train, 8 validation and 8 test acquisitions.
  - Three of the test acquisitions were already used to report results: the native North Sea scene and the two June 2020 RTC windows.
  - The other five test acquisitions are untouched.
- **Pins.** [`candidate-grd-inputs.json`](../data/splits/candidate-grd-inputs.json) pins:
  - the label tables;
  - every window file, with its calibration and noise annotation;
  - the 21 WorldCover tiles;
  - the EGM96 geoid grid.

## Step 2: can the labels, geolocation and calibration be trusted?

![Geolocation residual per window, and label response against random pixels](figures/grd_alignment.png)

### SARFish counts GRD rows from the last line

Planetary Computer keeps the SAFE line order: its 231 control points equal the product annotation's geolocation grid. Read literally, the SARFish rows put reviewed vessels a median 16 to 158 km from their published positions (median 99 km per window). Counting rows from the other end, `height − 1 − row`, fixes every acquisition, ascending and descending alike. The image test below confirms it to the pixel. We found no statement of this convention in the label file; it is encoded in `native_row()` with this evidence.

### Labels sit on radar returns

For every reviewed vessel we cut a 41 × 41 patch centred on its label. We subtract the patch median, then measure how bright the centre is and where the brightest nearby pixel lies. Random valid pixels from the same windows serve as the chance level.

| Measurement, 45 windows | Reviewed vessels | Random pixels |
|---|---:|---:|
| Mean VV excess at the label, median window | 11.3 dB (3.1 to 19.0) | −0.1 dB |
| Brightest pixel within 10 m, median window | 28% | 5% |
| Brightest pixel within 20 m, median window | 55% (37% to 72%) | 13% |

In all 45 windows the averaged label-centred image peaks within one pixel of the label. In 33 windows it peaks one column lower, which indicates a systematic offset of about half a pixel (5 m). Shifting every label one column changes the 10 m hit rate from 28% to 31%. This is too small to matter for the 50 m and 200 m association rules, so it is not corrected.

The same measurement on xView3's own rasters of three overpasses gives a reference:

| Overpass | GRD: VV excess, within 20 m | xView3 raster: VV excess, within 20 m |
|---|---:|---:|
| Lagos, 26 Jan 2020 | 16.4 dB, 53% | 16.3 dB, 63% |
| Adriatic, 20 May 2020 | 7.7 dB, 57% | 8.1 dB, 68% |
| North Sea, 28 Sep 2020 | 10.4 dB, 51% | 11.5 dB, 64% |

The GRD windows hold fewer of each scene's vessels than the full xView3 rasters (275, 108 and 59). Brightness at the label agrees within about 1 dB. The labels sit slightly less tightly on GRD returns, partly because of the half-pixel offset.

### Geolocation from the product's own control points

Training and evaluation use native pixel coordinates, so they do not depend on geolocation. The WorldCover water mask does, and so will AIS matching in the application. We therefore geolocated every reviewed vessel pixel through the product's control points and compared the result with its published WGS84 position.

| Geolocation of 4,268 reviewed vessel pixels | Median | 90th percentile | > 100 m | > 200 m | > 500 m |
|---|---:|---:|---:|---:|---:|
| Control points as published | 24.7 m | 65.4 m | 203 | 112 | 22 |
| Terrain and EGM96 geoid corrected | 5.5 m | 14.2 m | 23 | 10 | 1 |

Two effects explain the uncorrected error.

- **Terrain height.** Sentinel-1 places each control point at terrain height. Interpolating between a coastal mountain and the sea misplaces sea pixels. Where the four surrounding control points spanned more than 500 m of height, vessels were a median 458 m off and at most 852 m. This affected Norway, Croatia, Iceland and Bioko.
- **The geoid.** Sea control points are annotated at ellipsoid height 0, but mean sea level is the geoid: +12 to +66 m above the ellipsoid in these windows. This produced the latitude pattern in the grey points.

The correction moves each control point to the water surface the same pixel would image. That is (z − N) × cot(incidence) metres along ground range, where z is the control point's height and N is the EGM96 geoid height. A fixed IW incidence model avoids downloading another annotation file per product. It matched the annotated angles of five products within about 1°.

Every window's median error is now 3.9 to 14.8 m. Before the correction, medians were 7.3 to 71.8 m. Hainan has a mountainous coast, so this correction will matter there for position matching.

### Radiometry against xView3 on the same overpasses

We calibrate digital numbers to σ⁰ with each product's own calibration annotation. To compare against xView3, we took 80 × 80 patches of WorldCover permanent water and compared mean power at the same WGS84 points. For each reviewed vessel we compared the brightest pixel within 3 pixels.

| Overpass, band | GRD water | xView3 water | Noise level | GRD − xView3, water | Noise-subtracted − xView3, water | GRD − xView3, vessel peaks |
|---|---:|---:|---:|---:|---:|---:|
| Lagos VV | −26.1 | −28.9 | −28.8 | +2.8 | −2.3 | +2.1 |
| Lagos VH | −28.1 | −30.5 | −28.5 | +2.5 | −5.2 | +2.3 |
| Adriatic VV | −17.3 | −18.4 | −24.6 | +1.1 | +0.2 | +1.7 |
| Adriatic VH | −23.6 | −26.7 | −24.2 | +3.0 | −3.4 | +2.0 |
| North Sea VV | −21.3 | −22.3 | −29.7 | +0.9 | +0.2 | +1.6 |
| North Sea VH | −29.0 | −32.0 | −29.9 | +3.1 | −2.5 | +1.9 |

All values are in dB.

xView3 matches neither variant everywhere. Over bright VV water it equals noise-subtracted σ⁰ within 0.2 dB. Where water sits at the noise level (Lagos, and VH everywhere), it lies between the two variants. We keep calibration-only σ⁰ for three reasons:

- Its offset from xView3 is the more consistent: +0.9 to +2.8 dB in VV and +2.5 to +3.1 dB in VH.
- Noise subtraction drives dark water to non-positive power, which the contrast features cannot use.
- The calibration step is the same one the application needs.

Vessel peaks are 1.6 to 2.3 dB brighter in GRD. That fits smoothing by xView3's resampling to a map grid, but we have not verified the cause. A model trained on xView3 rasters therefore cannot be applied to GRD unchanged. The step 3 experiment trains on GRD directly. Its frozen-v2 comparison subtracts the offsets measured on Lagos, v2's own training acquisition.

### Water mask in radar geometry

Each radar pixel is geolocated (corrected), and its WorldCover class is read from the tile containing it. WorldCover leaves open ocean unclassified beyond its coastal buffer. In the first Lagos window every unclassified pixel lay at least 33 km from mapped land, with sea-level backscatter (−25.8 dB against −26.2 dB for mapped water and −8.4 dB for land). Unclassified pixels, and 3-degree cells for which the publisher has no tile, are therefore treated as ocean. This plays the role of the native product's ocean mask.

## Reproduce

From the repository root, with the ML extra installed:

```sh
# First run on a new checkout: fetches the pinned windows (3.3 GB), WorldCover tiles and geoid.
uv run --locked --extra ml python run.py --online pilot grd-alignment
# Afterwards, fully offline from the verified local copies.
uv run --locked --extra ml python run.py pilot grd-alignment
```

The command writes `alignment.json` (per-window results and pooled geolocation) and `alignment.png` under `data/processed/ml-pilot/v3/grd-alignment/`. Window choice and pinning ran once with `grd_review.pin_inputs()`. Rerunning it would re-select windows from the label file and rewrite the pins.

Contains modified Copernicus Sentinel data (2020). © ESA WorldCover project 2020, CC BY 4.0. EGM96 geoid from NGA (public domain), via the PROJ data CDN. Reviewed labels: xView3-SAR (CC BY-NC-SA 4.0) as republished in the native grid by SARFish; row-level labels and imagery stay local.

## Step 3: does ranking improve with many more acquisitions?

**Short answer.** More acquisitions cut the review workload of the high-recall queue by about 3.6 times on untouched acquisitions. Gains flatten after about 16 acquisitions. At the strict alert budget they are smaller and inconsistent. Neither operating goal pair is met: 90% recall needs 33 additional alerts per 100 km², and the five-alert budget queue credits 65% of vessels.

![Recall against review workload on untouched tests, and workload against training acquisitions](figures/grd_ranking.png)

### Set-up

Every GRD window goes through the revised coastal search unchanged: the WorldCover water mask, the same contrast floor and the same peak features. The permissive peak pools keep 409 of the 414 reviewed vessels in the untouched test windows. Four rankers then order those peaks. Each has two cutoffs, both frozen before any test acquisition was scored.

| Ranker | Trained on | Cutoffs chosen on |
|---|---|---|
| Radar contrast only | nothing | 8 validation acquisitions |
| Frozen v2 | xView3 raster of Lagos (424 vessel, 205 non-vessel peaks) | xView3 raster of the Adriatic (unchanged) |
| v2 recipe on GRD, Lagos only | GRD window of Lagos (237 vessel, 19 non-vessel peaks) | GRD window of the Adriatic |
| v3 | 29 GRD training acquisitions (2,281 vessel, 885 non-vessel peaks) | 8 validation acquisitions |

All learned rankers use v2's 14 peak features, the same background sampling and the same weighting. Frozen v2 is applied unchanged except that its absolute-dB features are shifted by the Lagos same-overpass offsets: vessel peaks for the peak values and water for the local medians. For v3, the validation pool chose among four model sizes, with v2's own size as the first. It picked 400 trees of depth 5 (learning rate 0.05). Recall at 90% on validation needed 53 additional alerts per 100 km² with that size against 64 with v2's.

The five untouched test acquisitions contain 414 reviewed vessels, 116 of them within 2 km of shore, over 15,628 km² of searched water. Three test acquisitions whose labels had already informed reported results are listed separately: Lagos (30 Jun), the Adriatic (18 Jun) and the North Sea (28 Sep).

### Untouched test acquisitions

| Ranker | High-recall queue: credited | within 50 m | within 2 km of shore | additional alerts / 100 km² | Budget queue: credited | additional alerts / 100 km² | Best recall at 5 / 100 km² (hindsight) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Radar contrast only | 381 / 414 (92.0%) | 337 | 111 / 116 | 97.1 | 162 (39.1%) | 5.0 | 39.1% |
| Frozen v2 | 403 / 414 (97.3%) | 361 | 113 / 116 | 181.1 | 331 (80.0%) | 21.2 | 35.5% |
| v2 recipe on GRD, Lagos only | 407 / 414 (98.3%) | 363 | 114 / 116 | 121.4 | 289 (69.8%) | 5.1 | 69.1% |
| **v3, 29 acquisitions** | 395 / 414 (95.4%) | 359 | 110 / 116 | **33.4** | 270 (65.2%) | 3.0 | **77.1%** |

The last column uses the cutoff that would have spent exactly five additional alerts per 100 km² on these acquisitions. It measures ranking quality only and is not a deployable queue.

What the table shows:

1. **More acquisitions mostly buy a lighter high-recall queue.**
   - v3 credits 95.4% of vessels with 33 additional alerts per 100 km².
   - The Lagos-only GRD ranker needs 121 for 98.3%, and frozen v2 needs 181 for 97.3%.
   - v3's queue misses 12 more vessels than the Lagos-only ranker. Eight of them are in southern Norway, where it credits 50 of 63.
2. **At the strict budget the gain is smaller.**
   - In hindsight v3 ranks best at five alerts per 100 km²: 77.1% against 69.1%.
   - Its frozen budget cutoff transferred conservatively, giving 65.2% at 3.0 alerts.
3. **No ranker reaches both goals.** The high-recall queue meets 90% recall at 6.7 times the alert budget. The budget queue meets the budget at 65% recall.
4. **A ranker trained on xView3 rasters does not transfer to raw GRD.**
   - Frozen v2's budget cutoff produced 21 alerts per 100 km², four times its target.
   - At a matched workload it ranks worse than radar contrast alone (35.5% against 39.1%).
   - Brightness offsets alone do not reconcile the two products.

Per acquisition, v3 lowers the high-recall workload in every untouched test window:

| Test window (centre) | Reviewed vessels | v3: credited, alerts / 100 km² | Lagos-only GRD: credited, alerts / 100 km² |
|---|---:|---:|---:|
| 5.4° N, 5.2° E (26 Feb) | 144 | 142, 30 | 143, 157 |
| 5.3° N, 5.1° E (21 Nov) | 74 | 73, 13 | 74, 41 |
| 4.1° N, 8.3° E (14 Apr) | 80 | 78, 8 | 79, 33 |
| 3.9° N, 9.3° E (22 May) | 53 | 52, 16 | 53, 129 |
| 57.9° N, 7.0° E (3 Apr) | 63 | 50, 107 | 58, 282 |

### Previously evaluated acquisitions

On the three acquisitions already used for reported results (352 reviewed vessels), the high-recall picture repeats:

| Ranker | High-recall queue | Additional alerts / 100 km² |
|---|---:|---:|
| v3 | 97.2% | 55 |
| Lagos-only GRD | 98.6% | 150 |
| Frozen v2 | 98.3% | 219 |

At five alerts per 100 km² in hindsight, the Lagos-only ranker does better than v3: 50.6% against 42.3%. One of the three is a Lagos acquisition, the same place as that ranker's only training acquisition. The budget-point advantage of v3 is therefore not consistent.

### More acquisitions, with diminishing returns

On the validation pool, the workload for 90% recall (best cutoff in hindsight, v2's model size, three random draws per size) falls as training acquisitions are added. Radar contrast alone needs 196 additional alerts per 100 km² on the same pool.

| Training acquisitions | 1 | 2 | 4 | 8 | 16 | 29 |
|---|---:|---:|---:|---:|---:|---:|
| Additional alerts per 100 km² at 90% recall, mean (range) | 128 (104–159) | 115 (81–142) | 91 (74–120) | 74 (71–76) | 63 (57–72) | 64 |
| Recall at 5 alerts per 100 km², mean | 48% | 48% | 46% | 50% | 56% | 53% |

Going from one to eight acquisitions cuts the mean workload from 128 to 74 and narrows the spread between draws from 55 to 5 alerts per 100 km². Beyond about 16 the v2-sized model stops improving, and recall at the strict budget barely moves at all. With these 14 features, more of the same labels is no longer the main lever. The next gains have to come from the features and model: for example image chips around each peak, wider context, or adjudicated non-vessels in place of unreviewed background. The [chip ranker](chip_ranker.md) followed: a CNN on image patches halves the high-recall workload at equal recall.

### Caveats

- **The windows sit on busy coasts.** Each was placed where reviewed vessels are densest, so clutter is heavy. Workloads here are far higher than v2's full-scene numbers (contrast alone needs 97 to 196 alerts per 100 km² for 90% recall). Compare rankers within this experiment only.
- **The acquisitions are untouched; the places are not.** Four of the five untouched test windows overlap training windows from other dates. Only the window at 3.9° N, 9.3° E covers an area without training data.
- **The sample is small.** Five acquisitions and 414 vessels, and the per-window results vary widely (southern Norway).
- **"Additional" does not mean "false".** Of v3's 5,215 additional high-recall alerts on the untouched tests, 348 match reviewed non-vessels. The other 4,867 are unresolved and may include unlabelled vessels.
- **One prior look at a test acquisition.** Before this run, a smoke test on a three-acquisition subset printed results for one untouched test acquisition. No setting was changed afterwards. Model size and every cutoff were selected by code on the validation pool.
- **The untouched tests are now used.** A future comparison needs new reviewed acquisitions, for example the xView3 public partition (labels released after the challenge; requires a login).

### Reproduce

```sh
uv run --locked --extra ml python run.py pilot candidate-grd   # about 11 minutes, offline
```

The run repeats the step 2 checks, then scans every window once into `data/processed/ml-pilot/v3/grd-scans/`, reused while the pinned inputs are unchanged. Outputs go under `data/processed/ml-pilot/v3/candidate-grd/`:

- `learning_curve.json`;
- one `frozen-<ranker>.json` per ranker: features, portable trees, cutoffs and provenance;
- `priority_training_examples.csv` for v3;
- `summary.json`: every split, queue and acquisition, plus where test windows overlap training areas;
- `ranking.png`.
