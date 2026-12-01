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

## Step 3: ranking with many acquisitions

Pending: the comparison against frozen v2 is implemented (`run.py pilot candidate-grd`) and will be reported here.
