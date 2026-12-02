# Why so few AIS matches, and what to evaluate against

**Short answer.** In the case below, 1 of 113 detections matched AIS. All three explanations hold, and each was measured:

- **(c) Public AIS does not describe these vessels at that hour.** GFW's own radar model found 39 vessels on the same pass and matched none of them to AIS, using its full feed vessel by vessel. On every 21:51 UTC pass there in three months, GFW matched 0 of 198 detections, against 56% on the 10:00 UTC passes over the same water.
- **(a) Most remaining detections are real, AIS-dark vessels.** Our detections cover all 39 of GFW's, and 29 of our 59 unmatched budget-queue detections are vessels GFW's model also found.
- **(b) Some detections are not vessels.** These are islets on that pass. On the daytime pass the same zone shows aquaculture lines, bridge piers and coastline: 385 of 721 budget-queue detections lie within 500 m of land.

So AIS is the question, not the yardstick. The detector is judged against labelled data and against an independent detector. AIS then tells, vessel by vessel, which detections are publicly identified, compared with what is normal for that place and hour. The application now shows all of this.

## The case

The observation was made off Pingtan Island (Fujian, Taiwan Strait):

- **Acquisition:** Sentinel-1C, 27 November 2026, 21:51 UTC (05:51 local), descending.
- **Zone:** 56 × 49 km, of which the pass covers 26%: a strip east of the island.
- **AIS:** GFW hourly presence, compared at cell level.
- **Result:** 113 high-recall detections (63 in the budget queue). One matched, 112 unmatched.

## What we measured

### 1. GFW's independent detector saw the same vessels, and found no AIS for them

GFW runs its own detector on every Sentinel-1 pass and matches each detection to AIS vessel by vessel, using satellite and terrestrial AIS. On this pass it found 39 vessels in the imaged strip and matched **0** to AIS. Each of the 39 has one of our detections within 1 km. Of our 63 budget-queue detections, 46 lie on a GFW detection.

![27 November 2026, descending pass: our detections (orange circles), GFW's detections (yellow squares: not matched to AIS by GFW) and GFW AIS presence cells in the overpass hour (purple)](figures/pingtan_descending.png)

### 2. The AIS share depends on the hour

From September to November 2026, inside the strip this pass covers:

| Passes | GFW detections | Matched to AIS by GFW |
|---|---:|---:|
| 13 ascending passes, 10:01–10:09 UTC (18:00 local) | 278 | 156 (56%) |
| 10 descending passes, 21:51 UTC (05:51 local) | 198 | **0** |

AIS was not absent at 21 UTC: GFW holds 55–65 presence cells per hour in the zone then. It was simply not where the radar vessels were; the median distance from our detections to the nearest presence cell was 4.2 km. These data cannot say why. Fleet behaviour at dawn, transponders switched off, and reception are all possible. Whatever the cause, public AIS does not describe those vessels at that hour.

### 3. The AIS share depends on the place

The share of GFW's radar detections that GFW matched to AIS, 28 October to 27 November 2026:

| Area | GFW detections | Matched to AIS |
|---|---:|---:|
| North Sea demo box | 78 | 95% |
| Singapore Strait | 1,068 | 94% |
| Dover Strait | 353 | 89% |
| Pearl River estuary | 237 | 87% |
| Vung Tau, southern Vietnam | 393 | 81% |
| Pingtan zone | 347 | 50% |
| Taiwan Strait, centre | 152 | 11% |
| Gulf of Thailand, offshore | 42 | 2% |
| Hainan box | 19 | 0% |

A 95% match rate in the North Sea and a 0% match rate off Hainan say little about the detector. They describe who broadcasts AIS, and who receives it, in each place.

### 4. Our detector also flags things that are not vessels on this kind of coast

The ascending pass of 24 November covers the whole zone, including Pingtan Island, the Haitan Strait and the mainland coast. It gives 721 budget-queue detections:

- 385 lie within 500 m of land.
- Many of the rest form regular lines and grids in the Haitan Strait. These are aquaculture or fishing structures, plus the bridge piers.

GFW found 42 vessels there that day and matched 37 to AIS. The ranker was trained on European and West African scenes, where such structures are rare.

![24 November 2026, ascending pass: budget-queue detections (blue: matched at cell level, orange: unmatched) and GFW's detections (green: matched to AIS by GFW, yellow: not matched)](figures/pingtan_ascending.png)

### 5. Fixed structures reappear on other passes; vessels do not

We compared the 24 November detections with those of 12 and 19 November:

| Radius | Budget-queue detections seen on another pass | Expected by chance (references shifted 1 km) | Of those on a GFW vessel |
|---|---:|---:|---:|
| 30 m (adopted) | 309 of 563 (55%) | 1.2% | 5 of 64 |
| 60 m | 374 of 563 (66%) | 5.2% | 9 of 64 |
| 100 m | 417 of 563 (74%) | 10.7% | 11 of 64 |

At 30 m, chance coincidences stay near 1% even in this dense zone. Floating aquaculture that swings on its moorings can move more than 30 m between passes and is then missed.

### 6. Hourly presence misses moving vessels

GFW matched 37 vessels to AIS on 24 November. The cell-level comparison matched only 19 of them. GFW's hourly presence records fewer cells than a moving vessel crosses: in the North Sea check, 14 cells in one hour where Danish AIS had about 75 vessels. The two North Sea checks agreed well because many of their vessels were moored or slow. Cell-level "unmatched" therefore overstates dark vessels in moving traffic. The application now takes GFW's vessel-level match wherever GFW detected the same vessel.

## What it means for the product

- **AIS match rate is a property of the place and hour, not a score of the detector.** A low rate is either the finding itself or the normal AIS picture. The application now shows what is normal there.
- **The detector is evaluated on labelled data and against an independent detector:**
  - On 131 untouched xView3 acquisitions, the budget queue found 59% of labelled vessels with 4.6 alerts per 100 km² that matched no labelled vessel. The high-recall queue found 86% with 26 such alerts ([public test](public_test.md)).
  - Off Pingtan, our detections covered all of GFW's vessels on both passes (39 of 39 and 42 of 42).
- **AIS answers a different question:** which of the detected vessels are publicly identified.
- **"Dark vessel" is a graded claim.** The strongest candidates have the most support. They are not seen on other passes, GFW's model detected them too, GFW found no AIS for them, and they lie away from shore.

**Should the match rate be raised?** No, not by loosening the matching: that turns dark vessels into false matches. What we should do is:
- **Remove what is not a vessel:** the persistence check now does this. Next, train on hard negatives mined from it.
- **Use the best AIS available:** position level where it exists, GFW's vessel-level matches elsewhere.
- **Present the result against the AIS share to expect.**

## What the application now does

Each reveal adds evidence beyond AIS (`ml/evidence.py`). The steps run after detection, are recorded in the result, and appear in the panel and the export.

1. **Fixed-structure check.** The detections are compared with two other Sentinel-1 passes within 30 days, chosen by coverage of the zone and then nearness in time. Detections seen within 30 m become fixed structures, unless already matched to AIS.
2. **GFW's detections of the same pass.** Each GFW cell goes to its nearest detections within the cell radius, as many as GFW counted. Where GFW matched the vessel to AIS, the detection is matched at GFW's vessel level. Otherwise it is marked as corroborated by GFW, without AIS.
3. **AIS share to expect.** GFW's detections in the zone over the previous 60 days, on all passes and on passes within 90 minutes of this one's time of day.
4. **Reading.** One sentence compares the AIS share with that expectation and counts the corroborated dark candidates.
5. **Distance to shore** for each detection (WorldCover, up to 500 m).

**On the two Pingtan passes (budget queue):**

| Pass | Before | After | Reading |
|---|---|---|---|
| 27 Nov, 21:51 UTC | 1 matched, 62 unmatched | 1 matched, 3 fixed, 59 unmatched | AIS share 2% against an expected 0% at this hour; 29 of the 59 unmatched are vessels GFW also found |
| 24 Nov, 10:08 UTC | 171 matched, 550 unmatched | 184 matched (13 via GFW), 325 fixed, 212 unmatched | AIS share 46% against an expected 60% at this hour |

On 24 November, 77 of the 212 remaining unmatched detections lie within 500 m of shore, and only 2 are GFW-corroborated. Most of the rest are the aquaculture lines in the Haitan Strait. That is the next thing to fix: hard-negative training, or a wider persistence radius for floating structures.

![The result panel for the 27 November pass](figures/map_app_evidence.png)

## Limits

- **Moored vessels:** a vessel moored in the same place on another pass is marked fixed, unless it is matched to AIS.
- **Publication delay:** GFW publishes a pass's detections three to five days later. Until then the result says so, and only persistence and the expectation apply.
- **Expectation coverage:** the expected AIS share counts GFW's detections only. Like ours, GFW's detector misses some small boats.
- **Cell assignment:** GFW's detections come per 0.01° cell. Where several of our detections fall in one cell, the nearest receive GFW's verdict.
- **Other passes cost time:** each new pass adds a radar window download (about a minute) the first time; repeats come from the cache.
