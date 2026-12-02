# Fresh test on the xView3 public partition

**Short answer.** On 131 acquisitions never used for anything before, the frozen chip ranker needs 33–42% fewer additional alerts than v3 at the same recall. It is lighter than v3 in every one of the 131 acquisitions, and better within the alert budget in all three regions. Neither operating goal is met: 90% recall takes about 54 additional alerts per 100 km² even with a hindsight cutoff, and the frozen high-recall cutoff lands at 86% recall rather than 90%.

![Recall against workload on the untouched public partition](figures/public_test.png)

## Set-up

- **Labels.** xView3's public partition was released after the challenge with reviewed labels (`public.csv`, SHA1-verified): 58,972 reviewed rows over 150 acquisitions.
- **Which acquisitions we use.** 131 of the 150. The other 19 are recorded with a reason in [`candidate-grd-public-inputs.json`](../data/splits/candidate-grd-public-inputs.json):
  - 9 are served by Planetary Computer only as a different product version;
  - 8 are absent from its catalogue;
  - 2 share a datatake with an acquisition already used in the GRD work.
- **Windows.** One 6144 × 6144 native window per acquisition (9 GB in total), placed like the development windows at the densest reviewed vessels. They hold 11,751 reviewed vessels, 6,720 of them within 2 km of shore, over 364,914 km² of searched water.
  - North Sea, Norway and Iceland: 64 acquisitions, 5,018 vessels.
  - Mediterranean and Adriatic: 35 acquisitions, 3,509 vessels.
  - West Africa: 32 acquisitions, 3,224 vessels.
- **Label placement.** Public labels exist only as WGS84 positions. Each was placed on the native grid through the product's control points, corrected for terrain and the EGM96 geoid ([GRD training data](grd_candidates.md)). Checked before any scoring: the brightest pixel lies within 20 m of the label for 55.0% of vessels (median window 57%), the same as validation labels in the native grid (55%).
- **Models.** Four rankers, all read from their frozen files and scored once, with nothing fitted or chosen on this data:
  - radar contrast alone;
  - v3;
  - the CNN alone;
  - the chip ranker.

## Results

| Ranker | High-recall queue: recall, additional alerts / 100 km² | Budget queue: recall, additional alerts / 100 km² | Best recall at 5 / 100 km² (hindsight) |
|---|---:|---:|---:|
| Radar contrast only | 84.7%, 157.5 | 24.9%, 4.7 | 25.4% |
| v3 | 87.9%, 57.8 | 50.6%, 5.3 | 49.0% |
| CNN alone | 85.5%, 26.7 | 52.8%, 4.1 | 57.5% |
| **Chip ranker** | **85.8%, 26.4** | **59.2%, 4.6** | **61.1%** |

The frozen high-recall queues stop at different recalls. At equal recall, with a hindsight cutoff per ranker (the first cutoff that reaches the recall):

| Additional alerts / 100 km² needed for | 80% recall | 85% recall | 90% recall |
|---|---:|---:|---:|
| Radar contrast only | 132.8 | 159.0 | 202.7 |
| v3 | 24.9 | 40.3 | 79.6 |
| CNN alone | 16.1 | 24.9 | 54.9 |
| **Chip ranker** | **14.4** | **23.8** | **53.7** |

*Corrected on 2 December 2026.* An earlier version of this table read the first of 60 curve points at or above each recall, which overstates the alerts (for example v3 at "85%" was v3 at 86.4%). The values above use the exact cutoff. They give 33–42% fewer alerts than v3, where the earlier reading gave 36–47%. Confidence intervals are in [what drives the model and how sure we are](model_drivers_and_uncertainty.md).

By region (frozen queues; hindsight recall at 5 alerts per 100 km² in brackets):

| Region | v3 high-recall | Chip high-recall | v3 budget | Chip budget |
|---|---:|---:|---:|---:|
| North Sea, Norway and Iceland | 84.4% at 80.2 | 80.1% at 35.2 | 45.4% at 7.0 (38.4%) | 54.4% at 5.7 (51.9%) |
| Mediterranean and Adriatic | 85.4% at 42.5 | 84.5% at 19.2 | 48.8% at 3.9 (53.9%) | 56.1% at 3.2 (65.1%) |
| West Africa | 96.0% at 27.9 | 96.2% at 15.9 | 60.9% at 3.5 (73.9%) | 70.1% at 3.7 (79.0%) |

What the test shows:

1. **The chip ranker's advantage holds on untouched data,** with almost the same relative size as on the earlier test pools. At 85% recall it needs about half v3's alerts. The CNN alone already beats the 14-feature model, so the course's descriptors-versus-CNN comparison comes out the same on a fully independent test.
2. **It is consistent.** The chip ranker's high-recall queue is lighter than v3's in all 131 acquisitions. Its budget queue credits more vessels in 115, the same in 4 and fewer in 12.
3. **The frozen high-recall cutoff transfers imperfectly.** It was chosen for 90% recall on 8 validation acquisitions and gives 86% here. Most of the shortfall is in the North Sea, Norway and Iceland (80%), where v3's cutoff keeps more vessels (84%) at more than twice the workload. Near shore, the chip queue credits 5,648 of 6,720 vessels against v3's 5,784.
4. **The goals remain out of reach.** 90% recall needs 54 additional alerts per 100 km² and the five-alert budget credits about 60%. West Africa comes closest (96% recall at 16 alerts; 79% recall at 5 in hindsight).

## Caveats

- **Windows sit on busy coasts.** As in development, windows were placed where reviewed vessels are densest. Workloads are not comparable with whole-scene numbers.
- **Labels are placed by geolocation.** Positions come from corrected geolocation rather than a native-grid label file. The placement check matches validation, and the 200 m association radius is far larger than the residual (median 5.5 m on validation). The 50 m counts may lose a little.
- **This is not a South China Sea result.** The regions are the same as in development (Europe and West Africa), though the acquisitions, dates and datatakes are all new. South China Sea performance still needs regional labels.
- **This test is now used.** A further comparison needs data not yet looked at.

## Reproduce

```sh
uv run --locked --extra ml python run.py --online pilot public-test   # first run: fetches 9 GB of pinned windows
uv run --locked --extra ml python run.py pilot public-test            # afterwards, offline
```

The first run took 1 h 48 min, mostly downloading; a rerun from the cached scans takes a few minutes. Outputs go under `data/processed/ml-pilot/v3/public-test/`:

- `summary.json`: all, per region, per acquisition, and the label-placement check;
- `curves.json`;
- `public_test.png`.
