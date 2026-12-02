# What drives the model, and how sure we are

**Short answer.** On the 131 untouched xView3 public acquisitions (11,751 reviewed vessels), the frozen chip ranker beats both the "flag bright spots" rule and the v3 trees in every one of 2,000 bootstrap resamples:

- **Recall at a workload of 5 additional alerts per 100 km²:** 61.1% (95% interval 57.0–65.6%), against 49.1% for v3 and 25.4% for the rule.
- **Alerts needed to find 85% of vessels:** the rule needs 6.7 times as many (5.0–8.7), and v3 1.7 times as many (1.5–1.8).

**What drives the predictions:** above all, how much the bright spot stands out from the surrounding sea in the cross-polarised VH channel.

- **v3 trees:** shuffling that contrast costs 45 of their 49 recall points.
- **Final chip ranker:** the CNN carries the ranking. Shuffling its output drops recall at 5 alerts per 100 km² from 61% to 7%; shuffling the v3 part costs 10 points.
- **The CNN itself** also relies most on the VH channels and on contrast with the patch, and looks almost only at the object: 96% of its mean evidence for "vessel" comes from the central 80 m.

`run.py pilot public-explain` reproduces everything here from the frozen models and the cached test scans. Nothing was retrained or re-tuned, so the test acquisitions stay untouched (`ml/explain.py`).

## How sure we are: bootstrap intervals

The unit of resampling is the acquisition, not the detection. Detections within one image share its sea state, wind and traffic, so they are not independent. Each resample:

1. draws 131 acquisitions with replacement;
2. pools their vessels, alerts and searched water;
3. recomputes every metric for every model.

The interval is the 2.5th to 97.5th percentile of 2,000 resamples. All models are scored on the same resamples, so the differences between them are paired and their intervals are narrower than a comparison of separate intervals would suggest.

![Estimates and 95% bootstrap intervals for the four rankers](figures/public_test_intervals.png)

**Frozen queues** (cutoffs chosen on validation, never on this test):

| Ranker | High-recall queue: recall | Its additional alerts / 100 km² | Budget queue: recall | Its additional alerts / 100 km² |
|---|---|---|---|---|
| Radar contrast only (benchmark rule) | 84.7% (82.2–86.9) | 157.5 (135.6–181.2) | 24.9% (22.1–27.8) | 4.7 (3.8–5.8) |
| v3 trees on 14 features | 87.9% (85.4–90.1) | 57.8 (49.3–67.5) | 50.6% (47.9–53.5) | 5.3 (4.4–6.4) |
| CNN on patches alone | 85.5% (82.8–88.0) | 26.7 (22.6–31.1) | 52.8% (50.3–55.3) | 4.1 (3.4–4.8) |
| **Chip ranker (frozen default)** | **85.8% (83.1–88.3)** | **26.4 (22.3–30.9)** | **59.2% (56.5–62.0)** | **4.6 (3.8–5.4)** |

**At equal workload or equal recall** (hindsight cutoffs on the pooled test; a 400-cutoff grid with linear interpolation, within 0.7 alerts of the exact cutoffs in [public test](public_test.md)):

| Ranker | Recall at 5 alerts / 100 km² | Alerts for 80% recall | Alerts for 85% recall | Alerts for 90% recall |
|---|---|---|---|---|
| Radar contrast only | 25.4% (22.7–28.5) | 132.7 (113.5–154.7) | 159.7 (136.7–187.2) | 202.7 (170.2–249.7) |
| v3 trees | 49.1% (44.5–54.1) | 24.9 (19.2–32.9) | 40.3 (29.5–56.2) | 79.2 (55.0–120.4) |
| CNN alone | 57.5% (53.5–61.8) | 16.1 (12.6–21.0) | 24.9 (18.5–37.3) | 55.0 (35.9–93.3) |
| **Chip ranker** | **61.1% (57.0–65.6)** | **14.5 (11.3–19.5)** | **23.8 (17.0–35.1)** | **53.8 (34.0–89.2)** |

**Paired differences** (chip ranker against each):

| Against | Recall gain at 5 alerts / 100 km² | Budget-queue recall gain | Alert ratio at 85% recall | Resamples where the chip ranker is better |
|---|---|---|---|---|
| Radar contrast only | +35.8 points (32.0–39.3) | +34.2 points (32.0–36.5) | 6.7× (5.0–8.7) | 100% |
| v3 trees | +12.1 points (10.4–13.8) | +8.5 points (7.2–9.8) | 1.69× (1.51–1.84) | 100% |

**What the intervals say:**

- **The gains are not luck of the draw.** Every paired interval excludes zero, and the chip ranker wins in all 2,000 resamples against both the rule and v3.
- **The 90% recall goal is not met.** The high-recall queue's interval, 83.1–88.3%, lies below 90%. The cutoff chosen on 8 validation acquisitions does not transfer exactly ([public test](public_test.md)).
- **The workload goal is met within uncertainty.** The budget queue's 4.6 additional alerts per 100 km² has an interval of 3.8–5.4, around the 5-alert target.
- **Deep in the ranking, uncertainty grows.** At 90% recall the chip ranker's interval spans 34–89 alerts, because few acquisitions hold the hardest vessels.

## What drives the predictions

### The v3 trees: 14 hand-made features

**Method: permutation importance on the test acquisitions.**

1. A feature, or a group of related features, is shuffled among the candidates of each acquisition, so each image keeps its own value distribution.
2. Every candidate is rescored with the frozen trees.
3. The loss in ranking quality is measured, as an average over 3 shuffles.

Without shuffling, the trees reach 49.0% recall at 5 alerts per 100 km², and need 40.3 alerts per 100 km² for 85% recall. The importances were measured after the test results were frozen, and no model choice used them.

![Recall points lost when each feature group is shuffled (v3 trees), and when each part of the chip ranker is shuffled](figures/drivers.png)

| Feature group | Features | Recall points lost at 5 alerts / 100 km² | Extra alerts / 100 km² for 85% recall |
|---|---|---:|---:|
| Contrast with the surrounding sea, VH | `vh_point`, `vh_patch` | 44.8 | +189 |
| Brightness at the peak (dB) | `vv_db`, `vh_db` | 19.6 | +75 |
| Local sea level (dB) | `local_vv_db`, `local_vh_db` | 18.7 | +82 |
| Shape of the bright spot | `bright_extent`, `elongation`, `signal_fraction` | 8.6 | +27 |
| Water context | `mapped_water`, `water_fraction` | 5.2 | +38 |
| Contrast with the surrounding sea, VV | `vv_point`, `vv_patch` | 1.8 | +17 |
| Crowding | `neighbours_200m` | −0.5 | +2 |

Shuffle-to-shuffle variation is at most 0.3 points. The strongest single features are:

| Feature | Points lost |
|---|---:|
| VH contrast over a 3 × 3 window (`vh_patch`) | 44.7 |
| VH brightness at the peak | 13.2 |
| Spread of the bright pixels | 12.8 |
| Local VH sea level | 12.1 |
| VV brightness at the peak | 10.1 |

**What this means:**

- **The cross-polarised channel does the work.** A ship's metal structure scatters radar energy into the cross-polarised VH channel, where the sea is dark. In the co-polarised VV channel, wind-roughened sea is bright too. Once VH contrast is known, VV contrast adds almost nothing.
- **Brightness and sea level act together.** The trees use both the peak's level and the level of the sea around it. A bright peak means more in a calm, dark sea than in a rough one.
- **Shape and water context help less.** They reject large bright areas and peaks at the water's edge.
- **Crowding and single-pixel contrasts add nothing measurable** once the rest is known.
- **Correlated features share their importance.** Shuffling one feature of a correlated pair understates the pair, which is why groups are reported. For example, `vv_point` alone shows −0.2 points.

### The final chip ranker: CNN and trees

The chip ranker scores each candidate as 0.75 × the CNN's output plus 0.25 × the v3 score. Each part is shuffled in turn:

| Part shuffled | Recall at 5 alerts / 100 km² | Points lost |
|---|---:|---:|
| None (frozen ranker) | 61.1% | — |
| CNN output (75% weight) | 6.8% | 54.3 |
| v3 score (25% weight) | 50.9% | 10.2 |

The CNN does most of the work, and the trees add a measurable 10 points. This agrees with the paired bootstrap above: the blend beats the CNN alone (61.1% against 57.5%).

### What the CNN looks at

**Sample:** 2,108 budget-queue radar patches (320 m across) from 12 test acquisitions, 4 per region. Of these, 644 lie on a reviewed vessel and 1,464 match none.

**Channel ablation:** one group of input channels at a time is set to a neutral value (the patch's median level, zero contrast, or all water), and the change in the CNN's output is recorded.

| Channels neutralised | Mean output drop, vessels | Mean output drop, false alerts |
|---|---:|---:|
| VH (level and contrast) | 7.0 | 8.1 |
| Contrast with the patch median (VV and VH) | 4.4 | 6.5 |
| Absolute levels (VV and VH dB) | 1.4 | 2.3 |
| VV (level and contrast) | 1.0 | 1.5 |
| Searched-water mask | 0.0 | 0.1 |

**Occlusion:** each 40 m block of the patch is replaced by the patch's sea level, and the drop in the CNN's output is recorded.

- **Vessels:** 96% of the mean positive effect lies in the central 80 m, and 74% in the block holding the peak.
- **False alerts:** the map has the same shape, with 95% in the central 80 m.

![CNN occlusion maps: mean effect over vessels and false alerts, and three examples](figures/cnn_occlusion.png)

**What this means:**

- **The CNN learned the same physics as the trees.** VH matters most, and contrast with the surroundings matters more than absolute brightness. Two different methods agree on the drivers, which supports that both learned something physical rather than an artefact of the data.
- **It looks at the object, not the wider scene.** A bright, compact spot within about 40 m of the peak is what makes it say "vessel".
- **That is also its main weakness.** False alerts have the same occlusion map: an aquaculture post, an islet or a pier that is bright and compact looks like a ship. The Pingtan case showed exactly this, and the [fixed-structure check](evaluating_detections.md) addresses it with a second pass rather than a wider view.
- **No vessel-versus-alert separation score is reported here.** The patches were chosen by the ranker's own score, so any separation measured within them would be biased by that selection. The ranking quality is in the bootstrap section.

## Reproduce

```sh
uv run --locked --extra ml python run.py pilot public-explain   # about 20 minutes
```

The outputs go to `data/processed/ml-pilot/v3/public-explain/`:

- `bootstrap.json`
- `importance.json`
- `cnn_sensitivity.json`
- the three figures above

The run uses the frozen model files and the public-test scan cache, and verifies their digests before starting.
