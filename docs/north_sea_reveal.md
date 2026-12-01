# North Sea reveal: radar detections against AIS on one real overpass

This is the first end-to-end run of the application's core idea, on the one historical case where everything exists at once:

- a Sentinel-1 overpass with reviewed labels;
- a frozen detector;
- raw AIS received at the same moment.

It turns detections into matched, unmatched, fixed-structure and insufficient-information alerts, and shows them on a map. It is a methods demonstration for the Danish North Sea, not a South China Sea result.

![The reveal map after pressing "Reveal hidden vessels": budget queue, radar overlay and AIS positions](figures/north_sea_reveal.png)

## Inputs

- **Radar.** Sentinel-1A, 28 September 2020, 17:18:00–17:18:31 UTC (xView3 `fc2f57371370c521v`).
  - Source: the pinned Planetary Computer GRD window, about 61 km across off Esbjerg, with 2,896 km² of searched water.
  - Processing: calibrated σ⁰ and terrain- and geoid-corrected geolocation (median 5.5 m), as in [GRD training data](grd_candidates.md).
- **Detector.** The frozen v3 ranker (`frozen-v3_many_acquisitions.json`, sha256 `4d240fc853ea…`) and both of its cutoffs, unchanged.
  - The high-recall queue holds 963 peaks; the budget queue holds 202.
  - This acquisition's labels had already informed an earlier report (the native North Sea test). It was not used to train or tune v3.
- **AIS.** The Danish Maritime Authority's received positions for that day, pinned by checksum.
  - 13,459 Class A/B reports from 83 vessels in a box around the window, within ±30 minutes.
  - The CSV has no timezone. It is read as UTC, which the earlier [clock check](archived_ais_and_radar_review.md) supports.
- **Fixed structures.** Global Fishing Watch's offshore infrastructure detections (Paolo et al. 2024, CC BY 4.0). We use the monthly composites within one month of the overpass: 142 structures in the window, almost all wind turbines.

## Method

1. **Imaging time.** Each pixel row's imaging time comes from the azimuth times in the product's calibration annotation. The window spans about 9 seconds.
2. **AIS position at that instant.** Each vessel's track is interpolated linearly between the reports either side of its own imaging time, if they are at most 10 minutes apart. Failing that, it is dead-reckoned from a report within 3 minutes. Otherwise the vessel is stale and not used for matching.
   - All 76 vessels in the window were interpolated.
   - The median distance in time to the farther bracketing report was 91 s.
3. **Where the radar shows a moving ship.**
   - Sentinel-1 places a target that closes on the radar at u m/s about u × R / V metres further along its flight path (R is the slant range, about 830 km; V is the satellite speed, 7.59 km/s).
   - At 10 knots straight across the swath that is about 320 m, more than the association radius used everywhere else.
   - Each AIS position is moved by this predicted displacement before matching.
4. **Matching.** Detections and displaced AIS positions are paired one-to-one: as many pairs as possible, then the smallest total distance, within 300 m.
5. **Status of each unpaired detection.**
   - **Insufficient AIS information**: no vessel whose reports arrive at least once a minute (median) was received within 10 km, or a stale vessel could have reached the spot.
   - **Fixed structure**: within 150 m of a GFW structure.
   - **Unmatched**: otherwise.

## Checks against the reviewed labels

**The motion correction works as the physics predicts.**
- 30 reviewed vessels lie within 1.5 km of an interpolated AIS vessel; 9 of those vessels are moving enough to matter.
- For those 9, the median along-track offset between the reviewed radar position and the AIS position is 286 m.
- After the predicted displacement it is 24 m; with the sign reversed it would be 570 m.
- The median ratio of observed to predicted offset is 0.97.

**The matcher agrees with xView3's own AIS correlation.** Using the 59 reviewed vessels in the window as perfect detections:

| Reviewed vessels | Matched | Unmatched | Insufficient AIS information |
|---|---:|---:|---:|
| xView3 correlated with AIS (`ais/manual`, 28) | 22 | 3 | 3 |
| xView3 found no AIS (`manual`, 31) | 1 | 22 | 8 |

The matcher finds an AIS partner for 22 of the 28 vessels xView3 linked to AIS, and for only 1 of the 31 it did not. xView3 used other AIS sources, including satellite AIS, so this is agreement rather than ground truth. The counts are identical at gates of 200, 300 and 500 m; at 100 m, 18 of 28 match.

**Reviewed fixed structures are recognised.** 239 of the 250 reviewed non-vessels in the window fall within 150 m of a GFW structure. No reviewed vessel lies within 3 km of one. The 150 m radius was chosen from these same labels, so this is a calibration, not an independent test.

## What the map shows

| Queue (frozen cutoffs) | Detections | Matched to AIS | Unmatched | Fixed structure | Insufficient AIS information |
|---|---:|---:|---:|---:|---:|
| Budget queue | 202 | 32 | 52 | 104 | 14 |
| High-recall queue | 963 | 63 | 435 | 162 | 303 |

Of the 76 AIS vessels positioned in the window, the high-recall queue detected 63. Each of the other 13 had a radar peak within 300 m that fell below the queue's cutoff. Most AIS vessels were stationary in or near Esbjerg harbour (median speed 0 knots; 7 above 2 knots).

Against the reviewed labels, the budget queue's 52 unmatched alerts are:

- 5 reviewed vessels that xView3 also found without AIS;
- 3 vessels xView3 linked to AIS that our matcher missed;
- 5 reviewed non-vessels that GFW's infrastructure layer does not cover;
- 39 peaks with no reviewed label, which could be anything.

Without the fixed-structure layer, 63 of the then 111 unmatched budget alerts would have been reviewed non-vessels, mostly turbines of the Horns Rev wind farms. **Masking fixed structures is not optional** wherever there are wind farms or platforms. The South China Sea has oil platforms and aquaculture.

The map is a single local HTML file:

- the window footprint, the radar image and AIS positions at the overpass;
- a "Reveal hidden vessels" button that switches on the precomputed detections, coloured by status;
- a switch between the budget and high-recall queues;
- optional layers: AIS positions moved by the predicted radar offset, and GFW's structures.

Clicking a detection shows its radar patch (VV, 480 m across), position, imaging time, model and version, review score and rank, queue, match or reception evidence, and that the result was computed offline. Clicking an AIS vessel shows its identity fields, motion, how its position was derived, its predicted radar offset, and why it was or was not detected.

## Limitations

- **One overpass, one region.** The fixed-structure radius and the reception rule were set on this scene, and many alerts are unreviewed.
- **"Insufficient AIS information" rests on a simple proxy:** a regularly received vessel within 10 km. Water without ships nearby therefore counts as unproven reception even where receivers cover it. Receiver positions and ranges would do better.
- **Ignored effects:** AIS antenna offsets from the hull centre, ship length, and the timing of individual AIS messages within the 30 s scene. The 300 m gate absorbs these. Gates of 200 to 500 m gave the same reviewed-vessel matches.
- **No small-vessel model.** Boats without AIS appear as unmatched; nothing distinguishes them from other unlabelled bright returns.
- **Not shareable as-is.** The map loads Leaflet and OpenStreetMap tiles from the internet and embeds Danish AIS identities. The Danish data terms have not been reviewed for redistribution, so the generated map stays in the ignored `data/processed/` folder.

## Reproduce

Run `pilot candidate-grd` first (it writes the frozen v3 ranker). Then:

```sh
uv run --locked --extra ml python run.py --online pilot reveal-north-sea   # first run fetches the GFW infrastructure file (12 MB)
```

Outputs go to `data/processed/ml-pilot/v3/reveal-north-sea/`:

- `index.html` and `radar.png`: open the HTML in a browser;
- `summary.json`: all counts and checks;
- `detections.parquet`: every detection with its status;
- `ais_at_overpass.parquet`: every positioned vessel with its displacement and detection outcome;
- `ais.parquet`: the filtered reports.

Contains modified Copernicus Sentinel data (2020). AIS: Danish Maritime Authority. Offshore infrastructure: Global Fishing Watch, Paolo et al. (2024), CC BY 4.0. Map tiles © OpenStreetMap contributors.
