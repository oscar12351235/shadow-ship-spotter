# Detections for the map application: `run.py detect`

One command turns any Sentinel-1 GRD product on Planetary Computer and any WGS84 box into a GeoJSON file the map application can draw. It works the same for a historical North Sea overpass and for the South China Sea. Nothing is tuned per call: every cutoff comes from a frozen model, and every input window keeps a receipt with file digests.

```sh
# First call for a new product or area: --online resolves the product and fetches its window.
uv run --locked --extra ml python run.py --online detect \
    --scene S1B_IW_GRDH_1SDV_20190318T104813_20190318T104842_015408_01CDA6_F3BE \
    --bbox 110.2 18.2 110.7 18.6
# Optional: --ais positions.csv (any provider), --model frozen.json, --no-chips, --output path
```

## What it does

1. **Find the product.** It resolves the exact product and reads its 231 control points, cached for offline use.
2. **Plan the window.** It finds the native window covering the box (plus 64 pixels), using geolocation corrected for terrain and the EGM96 geoid. It reports how much of the box the acquisition footprint covers. A box outside the footprint returns `state: "no_imagery"`, never "no vessels". Boxes needing more than 8,192 pixels (about 80 km) per side must be split.
3. **Prepare the image.** It fetches and calibrates the window and samples WorldCover water in radar geometry, exactly as in the [GRD experiments](grd_candidates.md).
4. **Find and score peaks.** It runs the coastal peak search and the frozen ranker, and keeps the high-recall queue inside the box. The default ranker is the [chip ranker](chip_ranker.md), with v3 as the fallback. Each detection records whether it is also in the budget queue.
5. **Assign statuses.**
   - **With `--ais`:** AIS is interpolated to each row's imaging time, moved by the predicted radar offset of moving ships, and matched within 300 m. See the [North Sea reveal](north_sea_reveal.md).
   - **With GFW hourly presence** (the API's `gfw-presence` source, or the `presence` argument): a cell-level comparison. A detection within the 0.01° cell's half-diagonal plus 350 m of a cell with AIS presence in the overpass hour is `matched` at cell level; with none that close but presence within 20 km it is `unmatched`; otherwise `insufficient`. Each detection carries `match_level: "cell"`. See [AIS and satellite sources](ais_and_satellite_sources.md) for the check against position-level matching.
   - **Without AIS:** every detection is `insufficient`, because nothing shows reception.
   - **Fixed structures:** for 2017–2021 scenes, unmatched detections within 150 m of GFW's offshore infrastructure become `fixed_structure`.
6. **Add GFW's predictions.** Where the local South China Sea extract has the scene, GFW's published predictions are added as a separate, labelled layer.

The AIS input is provider-neutral. It is a CSV or Parquet file with these columns:

| Column | Required | Meaning |
|---|---|---|
| `mmsi` | yes | Vessel identifier |
| `t` or `time` | yes | UTC epoch seconds, or an ISO 8601 time |
| `lon`, `lat` | yes | WGS84 position |
| `sog_kn`, `cog_deg` | no | Speed over ground (knots) and course over ground (degrees) |
| `name`, `ship_type`, `transponder`, `length_m` | no | Vessel details shown on the map |

A GFW API or any other source only needs a converter to this table. The backend writes Danish AIS read on demand in this form, with a JSON receipt beside it (archive URL, ETag, member, CRC32, bytes read); `metadata.ais.provenance` carries that receipt.

## Output contract (`schema: "sss-detections/1"`)

A GeoJSON `FeatureCollection` of points. Every feature's `properties.kind` says which layer it belongs to.

| `kind` | Properties |
|---|---|
| `detection` | `id`, `queue` (`budget` or `high_recall`), `rank`, `score`, `radar_contrast`, `imaged_utc`, `status` (`matched`, `unmatched`, `fixed_structure`, `insufficient`), `status_reason`, `ais_mmsi`, `ais_distance_m`, `match_level` (`position`, `cell`, `gfw-vessel` or null), `shore_m` (metres to WorldCover land, null beyond 500 m), `chip_png_base64` (VV patch, 480 m across, 48 × 48 px); the backend adds `persistence` (`passes_checked`, `seen_on`) and `gfw` (`detected`, `matched_to_ais`, `flag`, `cell_distance_m`) |
| `ais_vessel` | `mmsi`, `name`, `ship_type`, `sog_kn`, `cog_deg`, `position` (`interpolated`, `dead_reckoned`, `stale`), `report_gap_s`, `detected` |
| `gfw_prediction` | `gfw_category` (GFW's own AIS matching), `gfw_length_m`, `our_detection_within_200m` |

The top-level `metadata` object holds:

- **State:** `state` (`complete`, `partial_coverage` or `no_imagery`), `aoi_coverage_fraction` and the acquisition `footprint`.
- **Acquisition:** `scene`, `acquisition_utc`, and `window` with `searched_water_km2_in_window`.
- **Model:** `model`, with its name, file, sha256 and both frozen cutoffs.
- **Provenance:** `inputs`, with the window file digests, WorldCover tiles, geoid and whether the infrastructure layer was used.
- **Comparison layers:** `ais` and `gfw_reference` (counts by GFW category).
  - `ais` for position-level AIS gives the source file and digest, its provenance, counts and gate.
  - The backend adds `persistence`, `gfw_same_pass` and `ais_expectation` ([evaluating detections](evaluating_detections.md)).
  - `ais` for cell level gives `level: "cell"`, the source, `cells_in_area` (presence cells in the box in the overpass hour), `cells_with_margin` (including the 0.2° margin used for reception) and `match_radius_m`.
- **Counts:** `counts`, per status.
- **Radar image:** `radar_overlay` (when requested). It gives the bounds, pixel size, band and dB range of the PNG written next to the result.
- **`caution`:** the text the map must show beside unmatched detections.

The application should:

- draw `detection` features coloured by `status`;
- default to the budget queue;
- show the AIS layer before "Reveal";
- label the `gfw_prediction` layer as "GFW detections, matched to AIS by GFW", never as an AIS feed.

## Checks

**Same results as the pinned North Sea reveal.** On a box inside the pinned North Sea window, with the same Danish AIS, `detect` reproduced the pinned reveal's 360 detections: all within 15 m, with the same queue for every one, and the same status for 358. The other two were matched by `detect` and left unmatched by the reveal: with a smaller box, one-to-one matching sees a different set of competing vessels.

**South China Sea, Hainan, 18 March 2019.** The box 110.2–110.7° E, 18.2–18.6° N has 3,288 km² of searched water in its window.

- **Detections:** 268, of which 107 are in the budget queue.
- **AIS status:** all `insufficient`, as there is no AIS source.
- **Agreement with GFW:** of GFW's 85 published predictions in the box, 84 have one of our detections within 200 m, and 72 of those are in the budget queue.
- **Geolocation:** paired positions differ by a median of 18 m, an independent check of the geolocation in the South China Sea.
- **GFW's own AIS matching:** it matched 84 of its 85 predictions to no AIS, which shows how thin historical AIS is there.

GFW's predictions are another model's output, not ground truth.

These numbers are for v3. With the chip ranker, now the default, the North Sea box gives 196 high-recall detections (65 matched to AIS) instead of 360 (57 matched). The Hainan box gives 171 instead of 268, and all 85 GFW predictions have a detection within 200 m.

Both checks run in under a minute each, including the window fetch. The run time is dominated by the download (about 70 MB per 60 km window).

## Limits

- One scene per call. Choosing the scene for a date and area is the existing `run.py scenes` discovery; the application will chain the two.
- The reception proxy, the structure radius and the 300 m gate come from one North Sea scene. GFW infrastructure covers 2017–2021 only.
- The model was trained on Europe and West Africa. Agreement with GFW in one South China Sea box is encouraging, but it is not a reviewed regional evaluation.
