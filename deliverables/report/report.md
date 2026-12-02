---
title: "Shadow Ship Spotter"
lang: en
---

<div class="titlepage">
<p class="kicker">Introduction to Machine Learning – Group project · MSc in Financial Engineering 2026–2027 · Group [__]</p>
<h1>Shadow Ship Spotter</h1>
<p class="sub">Ranking satellite-radar detections of vessels for review, and comparing them with what ships report about themselves (AIS)</p>
<p class="meta">[Member 1] · [Member 2] · [Member 3] · [Member 4] · [Member 5] — submitted 2 December 2026</p>
</div>

<div class="box">

**Summary.**

- **The problem.** Ships that fish illegally or move sanctioned cargo can switch off their AIS transponder, but they still show up on satellite radar.
- **What the product does.** It finds bright spots on Sentinel-1 radar images of the sea and ranks them so that an analyst's limited review time goes to real vessels first. It then compares each detection with AIS to show which vessels are not publicly reporting.
- **Today's alternative** is a brightness threshold, i.e. ranking peaks by radar contrast with the surrounding sea. That rule is our benchmark.
- **Our ranker** blends gradient-boosted trees on 14 hand-made radar features with a small CNN that looks at the radar patch around each peak. It was trained on 29 labelled acquisitions and chosen on 8.
- **The test.** It was frozen, then tested once on 131 acquisitions never used before (11,751 reviewed vessels).
- **Results at an equal review budget of 5 extra alerts per 100 km²:** it finds 61% of vessels (95% interval 57–66%), against 25% for the threshold rule.
- **Results at equal recall:** to find 85% of vessels it needs 6.7 times fewer extra alerts (interval 5.0–8.7).
- **Limits.** It does not reach the 90% recall goal. Compact coastal structures fool it on Asian coasts. And an AIS mismatch is evidence for review, not proof of wrongdoing.

</div>

# 1. The product

**The client's problem.** Illegal, unreported and unregulated fishing is estimated to cost US$10–23.5 billion a year (Agnew et al., 2009). GFW's global satellite study found that about three quarters of industrial fishing vessels are not publicly tracked (Paolo et al., 2024). Sanctioned "dark fleet" tankers use the same tactic: they switch off the Automatic Identification System (AIS), the radio transponder through which ships broadcast their identity and position.

Radar satellites see ships whatever they broadcast. Sentinel-1 images coastal seas every few days, free of charge. The difficulty is volume: one 60 × 60 km image contains tens of thousands of bright peaks (waves, rocks, platforms, ships), and an analyst can review only a few dozen.

**Users and the decision supported.**

- **Public institutions** (fisheries agencies, coast guards) decide which radar contacts to send an analyst, an aircraft or a patrol to.
- **Marine insurers and banks' trade-finance or sanctions-compliance teams** decide which areas, dates and voyages to escalate for enhanced due diligence.

Both work under a **fixed review capacity**, or a **target share of vessels that must not be missed**. The product serves each with a ranked queue:

- a **budget queue**, sized for about 5 extra alerts per 100 km² of sea;
- a **high-recall queue**, aimed at missing few vessels.

**What it replaces, and the benchmark.** Without the product, an analyst scans the radar image, or a constant-false-alarm-rate style rule flags peaks brighter than their sea background. Our benchmark is exactly that rule: candidates ranked by their radar contrast alone, with the same queues and cut-offs chosen on the same validation data.

**What the client receives.** A map application with this workflow:

1. Pick a zone and a date, with planning layers showing where radar and AIS data exist.
2. See the AIS-reported vessels.
3. Press *Reveal hidden vessels*.
4. Get the ranked radar detections (Figure 1). Each is classed as matched to AIS, unmatched (with AIS reception shown nearby), fixed structure, or insufficient AIS information.
5. Inspect the evidence for each detection and export it (Appendix B).

<figure><img src="../../docs/figures/map_app_radar.png" alt=""><figcaption>Figure 1. The product: after "Reveal hidden vessels", the zone's Sentinel-1 radar image with each detection coloured by its comparison with AIS (blue: matched; orange: unmatched with AIS reception nearby; grey: insufficient AIS information).</figcaption></figure>

# 2. The data

**Sources.**

- **xView3-SAR** (Paolo et al., 2022): Sentinel-1 scenes from 2020 with vessel positions labelled from AIS and, in its validation and public partitions, reviewed by people.
- **SARFish:** the same reviewed labels in each product's native pixel grid. Because Microsoft Planetary Computer serves the identical ESA products, we could train on the product the application actually reads, raw Sentinel-1 GRD, rather than on xView3's processed rasters.
- **For the application:**
  - ESA WorldCover, for the water mask;
  - the Danish Maritime Authority's AIS archive (vessel positions);
  - Global Fishing Watch's API (hourly AIS presence and its own radar detections, used as context and as an independent reference).

**Unit of observation and target.** One observation is a **candidate peak**: a local maximum of radar contrast in searched water (Section 3). Its target is whether a reviewed vessel lies within 200 m, matched one-to-one; otherwise it is an alert that matches no reviewed vessel. Performance is reported per acquisition area.

**Splits, by acquisition (never by peak).**

| Partition | Acquisitions | Reviewed vessels | Use |
|---|---:|---:|---|
| Training | 29 | 2,281 vessel peaks, 885 reviewed non-vessels, 174,000 background peaks | fitting the trees and the CNN |
| Validation | 8 | 666 | choosing capacity, epoch, blend and both queue cut-offs |
| Test (GRD windows) | 8 (5 untouched, 3 previously reported) | 766 | second look, no selection |
| **Public test** | **131** | **11,751** in 364,914 km² of searched water | **single final test of the frozen models** |

The 45 training, validation and test windows are 6,144 × 6,144 pixels (about 61 km a side), one per acquisition, at a split rule fixed beforehand.

The public test covers three regions:

- North Sea, Norway and Iceland: 64 acquisitions;
- Mediterranean and Adriatic: 35;
- West Africa: 32.

Of the public partition's 150 acquisitions, 19 were excluded before scoring:

- 9 because Planetary Computer serves a different product version;
- 8 because they are absent from Planetary Computer;
- **2 because they share a satellite pass with the training work** (a leakage guard).

**Preparation.**

1. **Calibration** of raw digital numbers to backscatter (σ⁰, dB) with each product's own calibration annotation.
2. **Label placement.** SARFish counts image rows from the last line; we found and corrected this. After correction, labels sit on radar returns: the brightest pixel is within 20 m for 55% of vessels, against 13% for random pixels.
3. **Geolocation** from the product's control points, corrected for terrain height and the geoid. The median error on 4,268 reviewed vessels fell from 24.7 m to 5.5 m.
4. **Water mask** from WorldCover, resampled into radar geometry.
5. **Candidate search and features** (Section 3).

Everything is pinned by file digests, so every run uses identical inputs.

**Descriptive statistics** (training rows, median and interquartile range). Vessels stand far above the background, but **reviewed non-vessels (mostly platforms and turbines) look like vessels on every feature**. These are the hard cases.

| Feature | Vessels (2,281) | Reviewed non-vessels (885) | Background (174,000) |
|---|---|---|---|
| VH contrast with the sea, 3 × 3 window | 11.2 (5.7–28.5) | 13.5 (5.3–35.1) | 1.3 (0.9–2.4) |
| VV contrast with the sea, 3 × 3 window | 15.4 (5.9–46.8) | 17.1 (5.9–67.8) | 2.4 (2.3–2.8) |
| VV backscatter at the peak, dB | −4.0 (−8.8 to 3.7) | −3.9 (−8.5 to 2.5) | −13.7 (−17.2 to −9.0) |
| VH backscatter at the peak, dB | −11.8 (−16.1 to −5.8) | −12.2 (−16.6 to −6.0) | −23.9 (−27.2 to −19.2) |
| Local VH sea level, dB | −23.5 (−25.3 to −20.5) | −22.9 (−24.9 to −20.0) | −25.5 (−27.4 to −23.3) |
| Share of bright pixels in the 110 m patch | 0.28 (0.21–0.36) | 0.31 (0.23–0.36) | 0.06 (0.03–0.09) |

The 14 features are:

- VV and VH contrast with the surrounding sea, for a single pixel and a 3 × 3 window;
- VV and VH backscatter at the peak;
- the local VV and VH sea level;
- three shape measures of the bright spot;
- two water-context measures;
- the number of other peaks within 200 m.

The test set is heavily imbalanced: 4.34 million candidate peaks for 11,751 vessels, about 370 to 1.

# 3. The methods

<div class="pipeline">
<div><b>Radar window</b>Sentinel-1 GRD, calibrated to σ⁰; WorldCover water mask</div><div class="arrow">→</div>
<div><b>Peak search</b>contrast against a ring of sea; local maxima above a low floor (benchmark ranks these)</div><div class="arrow">→</div>
<div class="key"><b>v3 trees</b>gradient boosting on 14 features; pre-filter keeps 97% of validation vessels</div><div class="arrow">→</div>
<div class="key"><b>CNN</b>32 × 32-pixel (320 m) patch, 5 channels</div><div class="arrow">→</div>
<div class="key"><b>Blend and queues</b>0.75 × CNN + 0.25 × trees; budget and high-recall cut-offs</div><div class="arrow">→</div>
<div><b>Application</b>AIS comparison, fixed-structure check, GFW cross-check</div>
</div>

**Benchmark: radar contrast.** Each pixel's power is divided by the mean power of a surrounding ring of sea, for VV and VH, as a single pixel and as a 3 × 3 average. Local maxima above a low floor become candidates, ranked by this contrast. This assumes the sea background is homogeneous around the target, which fails near coasts, in wind fronts and next to other bright objects. That is why a learned ranker can help.

**v3: gradient-boosted trees on the 14 features.**

- **Why trees:** the features have different scales and interact non-linearly. For example, a given contrast means more over a dark, calm sea. Boosted trees handle this without scaling and are robust with a few thousand positives.
- **Training weights:** each acquisition contributes equally, with fixed class masses: vessel 0.5, reviewed non-vessel 0.1, background 0.4. Background is a random sample of peaks at least 250 m from every annotation.
- **Assumptions to keep in mind:**
  - background peaks may contain unreviewed vessels (label noise), so they are never counted as confirmed false alarms in evaluation;
  - rows from the same image are correlated, which is why every split and every uncertainty estimate works by acquisition.
- **Capacity chosen on validation:**

| Trees, depth, learning rate | 64, 3, 0.08 | 200, 3, 0.08 | 200, 5, 0.05 | **400, 5, 0.05** |
|---|---:|---:|---:|---:|
| Validation: additional alerts / 100 km² at 90% recall | 63.7 | 61.4 | 54.4 | **53.1** |

**CNN on radar patches.**

- **Why a CNN:** hand-made features summarise a bright spot in a few numbers. The CNN sees the spot itself: its shape, side-lobes and surroundings.
- **Input:** each candidate kept by the trees' pre-filter gets a 32 × 32-pixel patch (320 m) with five channels:
  - VV and VH in dB;
  - each relative to the patch median;
  - the searched-water mask.
- **Network:** three convolution blocks (16, 32 and 64 channels), pooling and a small head; about 81,000 parameters.
- **Training:** 12 epochs with flips as augmentation, on 2,281 vessel peaks, 885 non-vessels and 87,000 hard background peaks taken from the pre-filtered pool. The class weights are the same as for the trees.
- **Assumptions:** the evidence is local to the patch, and the network is translation-invariant.

**Blend, selection and queues.** The final score is a × trees + (1 − a) × CNN. Using validation only:

- the epoch and the blend weight a ∈ {0, 0.25, 0.5, 0.75} were chosen with the rule "fewest additional alerts at 90% recall", giving epoch 11 and a = 0.25;
- the two queue cut-offs were then frozen: 90% recall for the high-recall queue, and 5 additional alerts per 100 km² for the budget queue.

The benchmark and the trees received the same treatment, so the comparison is like for like. The course's comparison of descriptors against a CNN on identical data is the v3-against-CNN-alone line in every table.

# 4. The evaluation

**Metric.** We report recall of reviewed vessels against **additional alerts per 100 km² of searched water**. The second number counts alerts not credited to a reviewed vessel, which is the analyst's extra workload normalised by area. This matches the decision directly: capacity is a number of alerts, and zones differ in size.

We evaluate two operating points, the two frozen queues. We also compare rankings at equal workload (recall at 5 alerts per 100 km²) and at equal recall (alerts needed for 80, 85 and 90%), using hindsight cut-offs that measure ranking quality only.

**Out-of-sample protocol and leakage controls.**

- **Splits by acquisition.** All peaks of an image fall in one split, so the model is never tested on pixels of an image it trained on.
- **Every choice on validation only:** capacity, epoch, blend and cut-offs.
- **One final test:** the 131 public acquisitions were never used before and were scored once with the frozen files. The two acquisitions sharing a satellite pass with the training work were excluded.
- **Features come from radar pixels only.** Labels and AIS never enter the features. AIS is used only after ranking, in the application.
- **Other leaks we found and avoided:**
  - the SSDD benchmark's official split contains duplicate images on both sides, so it was kept out of model selection;
  - unreviewed background is never counted as a confirmed false alarm.
- **Time:** the data are acquisitions from 2020 in different places and on different dates. The task is not a forecast, so a split by acquisition respects the structure that matters (image-level correlation).

**Uncertainty.** We use a scene-level bootstrap. The 131 acquisitions are resampled with replacement 2,000 times, all metrics are recomputed on the pooled resample, and the 2.5th–97.5th percentiles are reported. All rankers are scored on the same resamples, so the differences are paired.

**Results on the public test (95% intervals).**

| Ranker | High-recall queue: recall, extra alerts / 100 km² | Budget queue: recall, extra alerts / 100 km² | Recall at 5 alerts / 100 km² | Extra alerts / 100 km² for 85% recall |
|---|---|---|---|---|
| Radar contrast (benchmark) | 84.7% (82.2–86.9), 157.5 | 24.9% (22.1–27.8), 4.7 | 25.4% (22.7–28.5) | 159.7 (136.7–187.2) |
| v3 trees | 87.9% (85.4–90.1), 57.8 | 50.6% (47.9–53.5), 5.3 | 49.1% (44.5–54.1) | 40.3 (29.5–56.2) |
| CNN alone | 85.5% (82.8–88.0), 26.7 | 52.8% (50.3–55.3), 4.1 | 57.5% (53.5–61.8) | 24.9 (18.5–37.3) |
| **Chip ranker (frozen)** | **85.8% (83.1–88.3), 26.4** | **59.2% (56.5–62.0), 4.6** | **61.1% (57.0–65.6)** | **23.8 (17.0–35.1)** |

<figure><img src="../../docs/figures/public_test.png" alt="" style="width:78%;margin:auto"><figcaption>Figure 2. Public test: share of reviewed vessels found against the analyst's extra workload, as the cut-off loosens. Markers are the frozen queues. Our ranker (green) dominates the benchmark (grey dots) everywhere below 90% recall.</figcaption></figure>

<figure><img src="../../docs/figures/public_test_intervals.png" alt=""><figcaption>Figure 3. Public test: estimates and 95% bootstrap intervals (resampling acquisitions).</figcaption></figure>

**Against the benchmark (paired):**

- **At the review budget:** the chip ranker finds **+35.8 percentage points** more vessels (32.0–39.3).
- **At equal recall:** for 85% recall, the benchmark needs **6.7 times** as many extra alerts (5.0–8.7).
- **Against the trees:** +12.1 points at the budget (10.4–13.8), and 33–42% fewer alerts at 80–90% recall.
- **Consistency:** the chip ranker wins in all 2,000 resamples against both.

**By region** (frozen queues):

| Region | High-recall queue | Budget queue |
|---|---|---|
| West Africa | 96.2% at 15.9 alerts | 70.1% at 3.7 alerts |
| Mediterranean and Adriatic | 84.5% at 19.2 alerts | 56.1% at 3.2 alerts |
| North Sea, Norway and Iceland | 80.1% at 35.2 alerts | 54.4% at 5.7 alerts |

The North Sea, with its oil and gas platforms, turbines and rough seas, is hardest.

# 5. Results and their limits

**What drives the predictions.** We used permutation importance on the test acquisitions. Each feature group is shuffled within each image, every candidate is rescored, and we measure the recall lost at 5 alerts per 100 km².

- **v3 trees:** they rely above all on **VH contrast with the surrounding sea**, which costs 44.8 of their 49 recall points when shuffled. Next come peak brightness (19.6 points) and local sea level (18.7), then shape (8.6) and water context (5.2). VV contrast (1.8) and crowding (0) add almost nothing once VH is known. This matches the physics: a ship's metal structure scatters strongly into the cross-polarised channel, where the sea is dark, while wind-roughened sea is bright in VV.
- **The chip ranker** relies mostly on its CNN. Shuffling the CNN's output drops recall from 61% to 7%; shuffling the trees' part costs 10 points.
- **The CNN** learned the same physics, which is reassuring because two different methods agree:
  - neutralising its VH channels lowers its output most, and contrast with the patch matters more than absolute level;
  - occlusion shows that 96% of its evidence for "vessel" lies within 80 m of the peak.

<figure><img src="../../docs/figures/drivers.png" alt=""><figcaption>Figure 4. Recall points lost when a feature group (left) or a part of the final ranker (right) is shuffled, public test.</figcaption></figure>

<figure><img src="../../docs/figures/cnn_occlusion.png" alt=""><figcaption>Figure 5. CNN occlusion: drop in the CNN's output when a 40 m block is replaced by the sea level (red: the block supports "vessel"). The network looks at the object itself, and vessels and false alerts look alike to it.</figcaption></figure>

**Gain in the client's terms.** Take a 50 × 50 km zone (2,500 km² of sea).

- **At equal recall:** to find 85% of the vessels, the threshold rule raises about **4,000** extra alerts; our ranker raises about **600**.
- **At a fixed capacity of 125 extra alerts:** our ranker finds about **61%** of the vessels, against **25%**.

**What AIS adds in the application.** After ranking, each detection is compared with AIS:

- vessel by vessel, where AIS positions are available (Danish waters, any day since 2006);
- otherwise at cell level, with GFW's hourly AIS presence.

A real case showed that AIS match rates describe the place and the hour more than the detector. Off Pingtan Island (China) at 05:51 local time, 1 of 113 detections matched AIS. GFW's own radar model found 39 vessels on the same pass and matched **none** of them to AIS, and it had matched 0 of 198 detections on every pass at that hour over three months, against 56% on the 18:00 passes. Each result therefore also reports:

- the AIS share to expect there and then (GFW, last 60 days);
- whether GFW's independent detector found the same vessel;
- whether the detection reappears on other passes within 30 m. On that coast, 55% of budget-queue detections did, against 1.2% by chance.

**What we cannot claim.**

- **The recall goal is not met.** The high-recall queue reaches 85.8% (83.1–88.3%), not 90%. The cut-off chosen on 8 validation acquisitions does not transfer exactly.
- **Geographic transfer.** The models learned from Europe and West Africa. On Chinese coasts, aquaculture posts, bridge piers and islets look like ships to the CNN: false alerts have the same occlusion pattern as vessels. The multi-pass check removes many of them, but the model itself is not adapted.
- **An unmatched detection is not evidence of wrongdoing.** AIS may be unreceived, the boat may be too small to carry it, or the detection may be clutter. The product ranks contacts for human review; it does not accuse.
- **What the intervals cover.** They reflect which acquisitions were sampled, not label noise or a different region. "Additional alerts" include some unreviewed real vessels, so precision is understated.
- **Coverage.** Sentinel-1 does not image the open South China Sea (0 acquisition days around the Spratlys in two months). There the product can show only third-party optical detections.

**With more time:**

- train on hard negatives mined automatically by the multi-pass check, and add reviewed labels from Asian waters;
- calibrate scores into probabilities;
- add an optical (Sentinel-2) detector;
- obtain vessel-level historical AIS for Asia through a licensed provider.

<div class="pagebreak appendix">

# Appendix A. Additional results

**Validation and held-out GRD test** (before the public test; reported in `docs/chip_ranker.md`):

| | v3 | CNN alone | Chip ranker |
|---|---|---|---|
| Validation, 8 acquisitions, 666 vessels: high-recall queue | 90.1%, 53.1 alerts | 90.1%, 26.5 | 90.1%, 25.5 |
| Validation: recall at 5 alerts / 100 km² | 52.7% | 55.3% | 61.3% |
| Test, 5 untouched acquisitions, 414 vessels: high-recall queue | 95.4%, 33.4 | 95.4%, 17.1 | 95.4%, 16.0 |
| Test: budget queue | 65.2%, 3.0 | 62.6%, 2.7 | 72.5%, 3.0 |

**Equal-recall comparison on the public test** (exact hindsight cut-offs, extra alerts per 100 km²):

| Recall | Contrast | v3 | CNN alone | Chip ranker |
|---|---:|---:|---:|---:|
| 80% | 132.8 | 24.9 | 16.1 | 14.4 |
| 85% | 159.0 | 40.3 | 24.9 | 23.8 |
| 90% | 202.7 | 79.6 | 54.9 | 53.7 |

<figure><img src="../../docs/figures/pingtan_ascending.png" alt=""><figcaption>Figure A1. Pingtan, 24 November 2026: budget-queue detections (blue: matched to AIS at cell level; orange: unmatched) and GFW's detections (green: matched to AIS by GFW; yellow: not). Regular lines in the strait are aquaculture structures.</figcaption></figure>

# Appendix B. The application

<div class="half"><figure><img src="../../docs/figures/map_app_planning.png" alt=""><figcaption>Figure B1. Planning layers: Sentinel-1 days imaged, footprints and AIS density.</figcaption></figure></div> <div class="half"><figure><img src="../../docs/figures/map_app_evidence.png" alt="" style="width:62%;margin:auto"><figcaption>Figure B2. Evidence beyond AIS for one result, with a one-line reading.</figcaption></figure></div>

# Appendix C. Reproducibility

The README gives the full order of execution. The key commands are:

<pre>uv sync --locked --extra ml --extra api --all-groups          # environment (Python 3.12, locked)
uv run --locked --extra ml python run.py pilot candidate-grd   # train v3 on GRD windows
uv run --locked --extra ml python run.py pilot chip-ranker     # train and freeze the CNN blend
uv run --locked --extra ml python run.py --online pilot public-test     # single final test
uv run --locked --extra ml python run.py pilot public-explain  # intervals and drivers
uv run --locked --extra ml --extra api python run.py --online serve     # application</pre>

The test suite covers data contracts, matching, evidence, the API and the bootstrap: 148 Python tests and 5 frontend tests.

# Appendix D. Contribution statement

<table class="left sign">
<tr><th>Member</th><th>Main contributions</th><th>Signature</th></tr>
<tr><td>[Name 1]</td><td>[e.g. data acquisition and validation]</td><td></td></tr>
<tr><td>[Name 2]</td><td>[e.g. candidate search and v3 trees]</td><td></td></tr>
<tr><td>[Name 3]</td><td>[e.g. CNN and evaluation]</td><td></td></tr>
<tr><td>[Name 4]</td><td>[e.g. application and AIS comparison]</td><td></td></tr>
<tr><td>[Name 5]</td><td>[e.g. report, sales deck, client analysis]</td><td></td></tr>
</table>

# Appendix E. Use of AI tools

<p class="small">[To be completed and confirmed by the group.]</p>

- **Tools.**
  - Claude Code (Anthropic) for code, data pipelines, experiments, the application and documentation drafts.
  - ChatGPT and Codex (OpenAI) for planning next steps and reviewing approaches.
- **Tasks.**
  - writing and testing data loaders and calibration;
  - the candidate search, the rankers and the evaluation code;
  - the FastAPI backend and React map;
  - the AIS and Global Fishing Watch adapters;
  - the bootstrap and permutation analyses;
  - drafting documentation, this report and the slides.
- **Main prompts (examples).**
  - "GRD label alignment and radiometric bridge check".
  - "Do the public test".
  - "Find a way to have AIS data … and satellite data more often".
  - "Look into why barely any AIS matching and what it means".
  - "Implement what drives predictions and confidence intervals".
- **How outputs were checked.**
  - Every change ran the automated tests (148 Python, 5 frontend) plus lint and type checks.
  - Results were reproduced from pinned inputs.
  - Independent references served as cross-checks: streamed AIS was compared with the pinned file (identical), and the detections with GFW's detector.
  - Models were frozen before the final test.
  - We reviewed figures and maps by eye.
  - Recomputation caught and corrected an error: the equal-recall gain was first reported as 36–47% from a coarse curve reading, and is 33–42% with exact cut-offs.

# References

<div class="small">

- Agnew, D. J. et al. (2009). Estimating the worldwide extent of illegal fishing. *PLoS ONE* 4(2): e4570.
- Paolo, F. et al. (2022). xView3-SAR: Detecting dark fishing activity using synthetic aperture radar imagery. *NeurIPS Datasets and Benchmarks*.
- Paolo, F. S. et al. (2024). Satellite mapping reveals extensive industrial activity at sea. *Nature* 625, 85–91.
- SARFish (Luckett, DSTG), native-grid xView3 labels and imagery, Hugging Face, Apache-2.0.
- Copernicus Sentinel-1 GRD via Microsoft Planetary Computer; ESA WorldCover 2020.
- Danish Maritime Authority AIS archive; Global Fishing Watch API v3.
- Pedregosa, F. et al. (2011). Scikit-learn: machine learning in Python. *JMLR* 12; Paszke, A. et al. (2019). PyTorch. *NeurIPS*.

</div>
</div>
