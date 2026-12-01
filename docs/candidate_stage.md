# Vessel candidates after the coastal-mask revision

We can now find and rank radar peaks across water and harbour edges, show which reviewed vessels the search excluded, and measure how many alerts an analyst would see. The original Lagos run credited 232 of 494 reviewed vessels. The revised queue credited 482. It takes substantially more review to achieve that recall. Two later tests on fresh acquisitions show that this queue still misses vessels, especially in the Adriatic.

## Where the original run lost vessels

The original 500 m ocean mask and background rule excluded 217 Lagos vessel centres. The detector found 232 of the remaining 277. At 149 of the 215 excluded centres marked as land by that mask, the independent 10 m land-cover product shows permanent water. The revised search admitted 211 of the 217 and credited 208. It also recovered 43 previously missed vessels inside the old search area and lost one previous match. Six reviewed centres still fell outside the revised search.

For a visual audit, we drew six of the original 600 unassociated candidates from each brightness quartile, plus eight randomly sampled excluded vessel centres. The 32 patches were shuffled and inspected in VV and VH before opening the sampling key. Of the 24 unassociated candidates, nine showed compact returns, eleven lay among repeating or extended features, and four were ambiguous. Six of the eight excluded centres touched a shoreline or quay in the imagery. These are provisional image interpretations by the coding assistant. None were promoted to a vessel or non-vessel training label. [Patch-by-patch observations](lagos_candidate_visual_audit.csv)

## How the revised stage works

1. **Find the search area.** We align the ESA WorldCover 2020 v100 permanent-water class to each 10 m radar grid. We search the water and a ten-pixel margin in each grid direction, which includes mixed shoreline and quay pixels. Within WorldCover gaps the native xView3 experiment uses its original ocean mask. The RTC experiment has no such fallback. At least 35% of the 25 × 25 reference ring outside a central 9 × 9 guard must be usable. Where too little mapped water surrounds a coastal target, we use valid local radar pixels for its background. The scored area therefore includes a narrow strip of land. Annual land cover can differ from conditions at the overpass. © ESA WorldCover project 2020. Contains modified Copernicus Sentinel data (2020) processed by the ESA WorldCover consortium. [WorldCover data access](https://esa-worldcover.org/en/data-access)
2. **Propose centres from the radar itself.** We compare peak brightness and 3 × 3 mean power against surrounding clutter in both channels. The stronger response wins after scaling single-pixel contrast by 0.45. A contrast floor of 2.25, a local-maximum radius of three pixels and suppression within eight pixels define the retained peak pool. The scan uses tiled reads with overlapping edges.
3. **Rank peaks for review.** Gradient-boosted trees use radar brightness, contrast, shape, water fraction and nearby peak density. For native xView3, Lagos supplied 424 reviewed vessel peaks and 205 reviewed non-vessel peaks. The RTC model used 128 vessel and 12 non-vessel peaks from two additional training acquisitions. These associations had to fall within 50 m of their reviewed centre and have no reviewed centre of the opposite class within 200 m. The models also use a separate sample of unreviewed background at least 250 m from every annotation. It may contain vessels. It never counts as confirmed false-alarm evidence. Priority scores order review and have no calibrated probability interpretation.
4. **Freeze the queues.** On the validation acquisition we compare ordering by radar contrast and by learned priority. For a 90% recall target, we choose the cutoff requiring the fewest additional reviews. Separately, we choose the highest recall achievable within an assumed five additional reviews per 100 km². The validation data selected the learned ranking for both queues and both radar products. Both cutoffs and the model are saved before test evaluation. Every underlying peak remains available, including those outside either queue.

## Measurements

Recall uses **all reviewed vessels inside each study region**, including those that fell outside the search mask. Associations use one candidate per reviewed centre within 200 m. Near-shore counts use published distances of at most 2 km, with unknown distances omitted from that column. The workload measure counts every queue item except a match to a reviewed vessel, per 100 km² of valid search area. Only a subset can be identified as false alarms from existing non-vessel labels. The unknown remainder needs independent review.

| High-recall queue | Credited / all | Credited within 50 m | Near shore | Total alerts | Reviewed non-vessel | Unresolved | Additional alerts / 100 km² |
|---|---:|---:|---:|---:|---:|---:|---:|
| Original Lagos (native) | 232 / 494 | 183 | 25 / 201 | 987 | 155 | 600 | 2.46 |
| Revised Lagos (native training) | 482 / 494 | 426 | 192 / 201 | 11,399 | 193 | 10,724 | 34.62 |
| Adriatic (native validation) | 369 / 410 | 321 | 180 / 195 | 15,414 | 75 | 14,970 | 44.57 |
| North Sea (native test) | 317 / 325 | 286 | 68 / 70 | 23,543 | 492 | 22,734 | 48.26 |
| Lagos, 7 Apr 2020 (RTC validation) | 178 / 197 | 157 | 75 / 89 | 477 | 3 | 296 | 27.05 |
| Lagos, 30 Jun 2020 (fresh RTC test) | 130 / 153 | 104 | 44 / 51 | 472 | 8 | 334 | 30.94 |
| Adriatic, 18 Jun 2020 (fresh RTC test) | 13 / 26 | 10 | 11 / 24 | 41 | 1 | 27 | 8.97 |

A preliminary Adriatic full-scene run with a narrower coastal margin and a fixed-grid contrast cutoff reached 375/410 but produced 219,247 alerts (654.34 additional alerts/100 km²). Refining the coastal search and using the validation-selected ranking reduced that queue to 15,414 while retaining the 90% target. Both the mask and scoring changed, so the improvement cannot be attributed entirely to ranking.

| Frozen queue selected for the five-alert budget | Vessels credited / all | Additional alerts / 100 km² |
|---|---:|---:|
| North Sea full scene | 190 / 325 | 3.14 |
| Fresh Lagos window | 61 / 153 | 7.06 |
| Fresh Adriatic window | 10 / 26 | 1.92 |

A cutoff selected for the budget can exceed it on a new acquisition. The North Sea was held out from candidate-model fitting and selection, although its labels had previously been used to evaluate the chip classifiers. The fresh Lagos and Adriatic tests used different dates and acquisition groups from the training and validation sets. Their geographic areas overlap development areas. Neither fresh test satisfied both the recall and workload goals. The Adriatic test has only 26 reviewed vessels. All 179 fresh-window vessels had a retained peak within 200 m before the queue cutoffs. The 36 missed by the high-recall queues were lost during selection. Dense coastal peak fields can produce coincidental associations within that radius.

## Fresh data and product checks

The personal xView3 link list returned HTTP 403. We retained the three original full scenes and ran a separate experiment on Planetary Computer terrain-corrected gamma-naught backscatter (RTC). We obtained **six** 4,096 × 4,096 two-band windows including one same-overpass product check, two training acquisitions, one validation acquisition and two test acquisitions. The Lagos windows centre on 3.43°E, 6.42°N and the Adriatic windows on 13.60°E, 43.60°N. The geometric window is 40.96 km per side; the valid search areas of the two test windows were 1,105.34 and 312.04 km². All dates are historical. The data contain modified Copernicus Sentinel data (2020). [Official RTC collection and processing description](https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc)

The RTC reader converts positive linear power to decibels, projects the reviewed WGS84 positions onto the actual RTC grid, and pins the cropped bands. It uses the parent ESA acquisition to preserve the existing split. Comparing the same Lagos overpass on 64 fixed patches per band gave a 20 m median displacement among sufficiently correlated patches and a 30 m 90th percentile in both bands. Median RTC brightness exceeded the native product by 2.51 dB (VV) and 3.20 dB (VH). Each experiment therefore fits and evaluates its own priority model. No application of the old CNN, AIS matching or South China Sea detection was part of this test. [RTC acquisition pins](../data/splits/candidate-rtc-inputs.json) · [Coastal input pins](../data/splits/candidate-v2-inputs.json)

## Reproduce and inspect

With the existing reviewed xView3 data installed, use the following commands at the repository root. The first two acquire missing public inputs when explicitly run with `--online`. Once those inputs are local, omit that flag to run offline. The visual review uses the Lagos v1 candidate and label CSVs produced by `run.py pilot lagos`. Each command publishes a new output directory only after successful completion. For a repeat run, append `--output` and a new directory name.

```sh
uv run --locked --extra ml python run.py --online pilot candidates
uv run --locked --extra ml python run.py --online pilot candidate-rtc
uv run --locked --extra ml python run.py pilot candidate-review
```

Open `data/processed/ml-pilot/v2/{candidates,candidate-rtc}/`. Each experiment has `frozen.json`, the traceable `priority_training_examples.csv`, and `summary.json`. Each scene directory has all retained peaks in `candidates.parquet`, a smaller `review_queue.csv`, per-label outcomes and `metrics.json`. Filter `active` for the recall queue or `priority_queue` for the smaller queue. Use `row`, `col` and the matching radar product to open a patch. The RTC rows and columns are relative to the cropped raster; its receipt gives the parent window offset. The blind-review images and sampling key are under `candidate-review/patches/`. When the revised native results are present at their default location, that folder also contains `lagos-before-after.png` and the paired vessel-centre table. Restricted raw images and row-level products stay local.

A follow-up retrained the ranker on the application's own GRD product with 29 training acquisitions and tested it on five untouched ones: [GRD training data and ranking](grd_candidates.md). The next development task is to review examples on both sides of the ranking cutoff, particularly Adriatic harbour returns and high-priority clutter. The verified search coverage supports that work now. Promotion to an automatic map layer needs both goals on new acquisitions and an independent estimate of false alerts. Hainan also needs regional image and label validation.
