# First xView3 ML pilot

The pilot answers two questions. Can a radar-brightness detector locate reviewed vessels across the Lagos scene? Given the centre of a reviewed object, can an image classifier distinguish a vessel from a non-vessel in a different scene? The second experiment starts from the annotation centre, so its scores do not measure an end-to-end detector.

## Reproduce the runs

Run these commands from the repository root with the local xView3 data installed. Lagos requires its VV and VH rasters, ocean mask and reviewed labels. The classifier comparison also requires the Adriatic and North Sea rasters. The reader checks the pinned inputs. The first dependency installation needs internet access. Both experiments then run locally on CPU without an AIS feed or an API key. [Data setup](../data/README.md) · [Split and input pins](../data/splits/training-v1.json)

```sh
uv sync --locked --extra ml --all-groups
uv run --locked --extra ml python run.py pilot lagos
uv run --locked --extra ml python run.py pilot classifiers
```

Each command prints a JSON summary and creates a directory under `data/processed/ml-pilot/v1/`. The directory appears after the run finishes successfully. To repeat a stage, choose a new destination, for example `uv run --locked --extra ml python run.py pilot lagos --output data/processed/lagos-repeat`. Keep imagery, row-level results and model artifacts local.

## Scene detection in Lagos

On 26 January 2020, Sentinel-1A acquired the scene between 05:29:56 and 05:30:25 UTC. The detector processes both 10 m radar bands in tiles. It aligns the publisher’s 500 m ocean mask to the radar grid by nearest-neighbour sampling and scores ocean-code-zero pixels with valid VV and VH. At least 75% of the surrounding reference pixels must also be valid water. This coarse mask matters around the coast. [xView3 dataset specification](https://iuu.xview.us/xview3_dataset_whitepaper.pdf#page=5)

The cell-averaging constant false alarm rate (CFAR) detector converts decibels to linear power. In each band it divides the centre pixel’s power by the mean power in a 25 × 25 window excluding the central 9 × 9 pixels. A candidate needs a peak at least 15 times brighter than its background in either band. Nearby peaks are suppressed within eight pixels. The saved score is this brightness ratio. The pilot has no calibrated probability of vessel presence or false alarm.

A candidate can match one reviewed centre within 200 m. The evaluation first assigns reviewed vessels, then non-vessels, then unknowns. Within each group it maximises the number of matches and minimises total distance. These associations compare radar candidates with xView3 labels and use no position reports.

| Lagos measurement | Result |
|---|---:|
| Scored water area | 30,635.55 km² |
| All reviewed vessel centres | 494 |
| Reviewed vessel centres in scored area | 277 |
| Matched / missed within scored area | 232 / 45 |
| Recall within scored area | 83.8% |
| Candidates across scored area | 987 |
| Candidates matched to a reviewed non-vessel | 155 |
| Candidates without a reviewed association | 600 |

The ocean mask excluded 215 reviewed vessels and two more had insufficient reference water. Across all 494 reviewed vessels, the run credited 232 (47.0%). The 155 reviewed non-vessel matches give direct evidence of false alarms. The 600 remaining candidates need independent review to estimate full-scene precision.

Open `lagos/overlay.png` for the whole scene and a zoom on its densest group of scored vessel labels. `candidates.csv` records the scene, UTC interval, native pixel, WGS84 position, winning band, brightness ratio and review association. `reviewed_labels.csv` records misses and the reason each excluded label fell outside scoring. `summary.json` contains settings, input hashes, area and counts. [Detector and evaluation code](../src/shadow_ship_spotter/ml/cfar.py)

## Classifying the centre of a radar patch

Both models use the same 48 × 48 crop centred on each reviewed annotation. Masked pixels and patch edges retain their missing-data status. A negative example has a reviewed non-vessel at the centre, even if another vessel appears elsewhere in the crop. Both models learn from manual and combined AIS/manual xView3 annotations. The reader omits AIS-only weak labels, and one Lagos annotation had an unknown centre class.

| Split | Scene | Vessel centres | Non-vessel centres | Use |
|---|---|---:|---:|---|
| Train | Lagos | 494 | 220 | Fit model weights and normalisation |
| Validation | Adriatic | 410 | 79 | Choose settings and score thresholds |
| Test | North Sea | 325 | 751 | Evaluate frozen models |

The traditional classifier is class-balanced logistic regression on brightness, variation, local contrast and valid-pixel fractions in VV and VH. The small convolutional neural network (CNN) learns from both bands and a valid-pixel mask. Each scene is a separate acquisition. Settings maximise Adriatic balanced accuracy, the mean of vessel recall and non-vessel recall. The run freezes settings and weight hashes before loading North Sea chips for evaluation. Validation selected logistic regression with `C=10` and threshold 0.30, and the CNN at epoch 4 with threshold 0.75.

| North Sea holdout | Vessels found / 325 | False positives / 751 | Precision | Vessel recall | Balanced accuracy |
|---|---:|---:|---:|---:|---:|
| Image features + logistic regression | 232 | 638 | 26.7% | 71.4% | 43.2% |
| Small CNN | 22 | 2 | 91.7% | 6.8% | 53.3% |

The feature classifier called most non-vessels vessels. The CNN missed 303 of 325 vessels. Neither result supports deploying a classifier in the South China Sea. Only one acquisition contributes to each split.

`classifiers/chip_predictions.csv` gives the label, split, acquisition group, source, scores and decisions per chip. `excluded.csv` records exclusions. `summary.json` includes confusion counts, F1 and average precision for all three splits. `frozen.json` records validation trials, thresholds, seed, package versions and hashes for the saved models. The same scoring function used for the report can reload those models for aligned, floating-point xView3 VV/VH chips. [Classifier implementation](../src/shadow_ship_spotter/ml/classifiers.py)

## Follow-up

With 29 training acquisitions on the GRD product, the comparison reverses: a CNN on candidate patches halves the review workload of the descriptor model at equal recall ([chip ranker](chip_ranker.md)). The coastal-mask revision, review of unassociated Lagos peaks and candidate-centred ranking are complete. The follow-up reports both whole-scene tests and two fresh acquisition windows, including how many alerts must be reviewed to recover the vessels. [Candidate-stage revision](candidate_stage.md)
