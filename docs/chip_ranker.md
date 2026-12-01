# Image-chip ranker: a CNN on top of v3

**Short answer.** A small CNN looking at the radar patch around each peak halves the review workload of the high-recall queue at the same recall. Blended with v3's score, it also raises recall within the alert budget. This held on the validation pool used for selection and on two held-out test sets used for no choice. A fresh test on 131 untouched acquisitions of the xView3 public partition confirmed it: 36–47% fewer additional alerts than v3 at equal recall, lighter in every acquisition ([public test](public_test.md)). It is now the default ranker for `run.py detect`. The pure descriptors-versus-CNN comparison on identical partitions, which the course asks for, also favours the CNN.

![Recall against workload: v3, the CNN alone and the frozen chip ranker](figures/chip_ranking.png)

## How it works

- **Pre-filter.** The frozen v3 ranker keeps the peaks it scores at or above the cutoff that retains 97% of validation vessels. That is 73,026 of the validation peaks. All other peaks stay available to reviewers, but rank after every kept peak.
- **Patches.** Each patch is 32 × 32 native pixels (320 m) with five channels:
  - VV and VH in dB;
  - each band relative to the patch median;
  - the searched-water mask.

  Patches come from the same calibrated GRD windows as v3 ([GRD training data](grd_candidates.md)).
- **Training.** The 29 training acquisitions supply 2,281 reviewed vessel peaks, 885 reviewed non-vessel peaks and 87,000 background peaks. Background is at most 3,000 per acquisition, at least 250 m from every annotation, and taken from the pre-filtered pool, so the CNN learns the hard cases. Classes carry v3's weights (vessel 0.5, non-vessel 0.1, background 0.4 per acquisition).
- **Network.** Three convolution blocks (16, 32 and 64 channels), mean and max pooling, and a small head: 81,000 parameters. Training ran 12 epochs on CPU with flips as augmentation, about 18 minutes.
- **Selection on validation only.**
  - After each epoch, the 8 validation acquisitions scored four blends: score = a × v3 + (1 − a) × CNN, with a = 0, 0.25, 0.5 or 0.75.
  - The rule was v2's: the fewest additional alerts at 90% recall.
  - It chose epoch 11 with a = 0.25. Both queue cutoffs were then frozen, also on validation.

## Results

| | v3 | CNN alone | **Chip ranker (frozen)** |
|---|---:|---:|---:|
| **Validation (8 acquisitions, 666 vessels; selection)** | | | |
| High-recall queue: recall, additional alerts / 100 km² | 90.1%, 53.1 | 90.1%, 26.5 | 90.1%, **25.5** |
| Budget queue: recall at 5 alerts / 100 km² | 52.7% | 55.3% | **61.3%** |
| **Test (5 acquisitions, 414 vessels; second look, no selection)** | | | |
| High-recall queue: recall, additional alerts / 100 km² | 95.4%, 33.4 | 95.4%, 17.1 | 95.4%, **16.0** |
| Budget queue: recall, additional alerts / 100 km² | 65.2%, 3.0 | 62.6%, 2.7 | **72.5%, 3.0** |
| Best recall at 5 alerts / 100 km² (hindsight) | 77.1% | 80.7% | **82.6%** |
| **Previously evaluated (3 acquisitions, 352 vessels)** | | | |
| High-recall queue: recall, additional alerts / 100 km² | 97.2%, 55.2 | 94.3%, 30.5 | 95.2%, **29.7** |
| Budget queue: recall, additional alerts / 100 km² | 55.4%, 7.8 | 62.8%, 6.6 | **69.6%, 7.8** |
| Best recall at 5 alerts / 100 km² (hindsight) | 42.3% | 52.3% | **55.4%** |

The hindsight rows use the cutoff that would have spent exactly five additional alerts per 100 km² on that pool. They measure ranking quality, not a deployable queue.

### What the comparison shows

- **The high-recall workload halves at equal recall.** On the 5 test acquisitions it falls from 33 to 16 additional alerts per 100 km², with the same 395 of 414 vessels credited and the same 359 within 50 m. Near shore it credits 108 of 116 vessels, against 110 for v3.
- **The budget queue finds more vessels for the same workload.** On the test pool it credits 300 vessels instead of 270, at 3.0 alerts per 100 km².
- **The image patch carries most of the gain.** The CNN alone already halves the workload. Blending in a quarter of v3's score mainly helps the strict budget.
- **On the three previously evaluated acquisitions,** the high-recall queue loses 7 vessels (335 against 342 of 352) for 46% fewer alerts.
- **Through the application path (`run.py detect`):**
  - On the North Sea box, high-recall alerts fall from 360 to 196 while AIS-matched detections rise from 57 to 65.
  - On the Hainan box, they fall from 268 to 171, and all 85 of GFW's published predictions still have a detection within 200 m (84 with v3).

Neither operating goal is met yet. 90% recall still needs 16 to 30 additional alerts per 100 km², not 5. Most alerts that are not reviewed vessels are unreviewed, and fixed structures such as platforms and turbines remain a large share of the reviewed non-vessels.

### Caveats

- **The test sets in the table are a second look.** They were reported once for v3 and are re-used here without any selection. The [fresh public-partition test](public_test.md) has since confirmed the gain.
- **Validation was used heavily.** It chose among 12 epochs and 4 blends, and validation workload varied by up to about 8 alerts per 100 km² between neighbouring epochs. The held-out gains are smaller in relative terms but consistent.
- **The pre-filter caps recall.** It retains 97% of validation vessels, so the chip ranker cannot rank a peak that v3 scored lower above it.

## Reproduce

```sh
uv run --locked --extra ml python run.py pilot chip-ranker   # about 18 minutes on CPU, offline
```

Run `pilot candidate-grd` first; it writes v3 and the cached scans. Outputs go to `data/processed/ml-pilot/v3/chip-ranker/`:

- `frozen-chip.json`: pre-filter, blend, cutoffs, channel definitions, weight digest;
- `chip_cnn.pt`: the weights;
- `training_log.json`: validation per epoch and blend;
- `summary.json`: every split and queue;
- `curves.json` and `chip_ranking.png`.

The frozen weights reproduce the reported queues exactly.
