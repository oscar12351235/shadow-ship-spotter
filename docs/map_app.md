# Map application (React)

The map is the interface the project set out to build (`context.md` §2). Pick an area and a date, see the AIS vessels at the satellite overpass, press **Reveal hidden vessels**, and inspect the evidence behind each radar detection. It runs against the [backend](backend.md); every result is the GeoJSON contract in [inference](inference.md).

![North Sea, 28 September 2020: detections by status after "Reveal", with one detection's evidence](figures/map_app_north_sea.png)

## Run it

Build the map once (Node 20 or later), then start the backend. It serves both the map and the API on one address:

```sh
(cd frontend && npm install && npm run build)       # once, and after frontend changes
uv sync --locked --extra ml --extra api --all-groups
uv run --locked --extra ml --extra api python run.py --online serve --port 8000
# open http://127.0.0.1:8000/
```

Use a port of 1024 or above; macOS refuses lower ports to normal users.

While changing the frontend, run `cd frontend && npm run dev` as well and open http://localhost:5173. It reloads on save and proxies `/api` to the backend on port 8000. Without a build, `http://127.0.0.1:8000/` returns short instructions instead of the map. `npm test` runs the unit tests.

## What the user does

1. **Area.** The visible map area is used by default, or the user draws a zone; a drawn zone takes precedence. The panel shows the size. Areas above 60 km per side are refused with a message: the backend processes one radar window of at most about 80 km, and a tilted swath needs margin.
   - **Plan the zone with coverage:** three layers for the map view and the chosen date help place a zone where data exists:
     - **Sentinel-1 days imaged, ±7 days:** one blue hue, darker for more days. Uncoloured sea is not imaged in that period.
     - **Footprints on the date.**
     - **AIS data that day:** GFW presence on its 0.1° grid, drawn as purple dots.

     They follow the map, for views up to 30° across. Where radar is imaged but AIS is sparse, expect few AIS matches.
2. **Date and acquisition.**
   - **Find imagery** lists the Sentinel-1 acquisitions for that date and area, each with its UTC time and coverage. Their footprints are drawn on the map.
   - A strip of 15 days outlines the days with Sentinel-1 imagery. A purple dot marks days with Global Fishing Watch (GFW) Sentinel-2 vessel detections. These are often days without radar, and include the open sea that Sentinel-1 does not image.
   - **Other satellite looks** shows GFW's Sentinel-2 and Sentinel-1 detections for the chosen day as 0.01° cells. A filled cell means GFW did not match the detection to AIS. They are GFW's detections, shown as context.
   - A date without imagery shows "No imagery available for this date and area", never "no hidden vessels".
3. **AIS at the overpass.** The panel lists the AIS sources that apply, best first, and the user picks one ([AIS and satellite sources](ais_and_satellite_sources.md)):
   - **Danish Maritime Authority (vessel positions):** any acquisition in Danish waters from March 2006 to three days ago. A day already on disk shows each vessel's report nearest the overpass. Otherwise the job reads it from the public archive, which adds a minute or a few to the first reveal.
   - **GFW AIS presence (cell level):** worldwide from 2017 to about five days ago. It shows the 0.01° cells where GFW heard AIS in the overpass hour.
   - **No AIS:** every detection is "insufficient AIS information".
4. **Reveal hidden vessels.**
   - The backend job runs with visible progress: the current stage, such as fetching the radar window or scoring candidates.
   - The result replaces the AIS layer with vessels positioned at their imaging time, and adds the detections.
   - Detections are coloured by status: matched (blue), unmatched (orange), fixed structure (green), or insufficient AIS information (grey).
5. **Radar view.**
   - After a reveal the map switches to the zone's radar image: Sentinel-1 VV backscatter on a dark background, from −25 to 0 dB.
   - The image uses about 16 m pixels for a 30 km zone, with up to 2,048 pixels on the long side. Detections and AIS stay on top.
   - **Map**, **Radar** and **Radar on map** switch between views. Hiding the detection layer shows the bright ship returns underneath.
   - The backend writes the image with each result, so cached results include it.
6. **Inspect.**
   - **Counts:** AIS-visible vessels (or, at cell level, presence cells in the overpass hour), detections, and each status. A cell-level result says so, and states what "matched" and "unmatched" mean there.
   - **Evidence beyond AIS:**
     - the AIS share to expect here (GFW, last 60 days, at this time of day and on all passes);
     - the AIS share among this queue's moving detections;
     - GFW's radar model on the same pass (vessels found, matched to AIS by GFW, how many we detected);
     - the fixed-structure check against other passes;
     - a one-sentence **Reading**: whether the AIS share is normal for the place and hour, and how many unmatched detections GFW corroborates.

     See [evaluating detections](evaluating_detections.md).
   - **Queue switch:** the budget queue is the default, with the high-recall queue available. "What are the two queues?" explains them with the measured recall and false-alert rate of each.
   - **Export observation (.zip):** `summary.md` (what, how, counts, evidence, budget-queue table), every detection as CSV and GeoJSON, the radar patches and the radar image. A copy is kept under `data/processed/exports/`; quoting the observation id is enough to discuss it.
   - **Layer toggles:** detections, AIS, and GFW detections. GFW's layer is labelled "matched to AIS by GFW", never as an AIS feed.
   - **Evidence panel:** clicking a detection shows:
     - its radar patch, status and reason;
     - position, imaging time, model, score, rank and queue, and radar contrast;
     - any matched MMSI and distance;
     - distance to shore, GFW's verdict for the same vessel, and whether it was seen on other passes;
     - whether the result was computed now or loaded from an earlier run.

     **Copy details** puts a plain-text summary on the clipboard; **Download JSON** saves the detection.
   - **Caution:** the backend's text beside unmatched detections stays visible with the results.

![Radar view of the North Sea zone: Sentinel-1 VV backscatter with the detections and AIS on top](figures/map_app_radar.png)

![Planning layers over Pingtan: Sentinel-1 days imaged (blue), the footprints on the date, and AIS data (purple dots)](figures/map_app_planning.png)

![Pearl River estuary, 27 November 2026: detections compared with GFW AIS presence at cell level](figures/map_app_cell_level.png)

![Spratly Islands, 13 November 2026: no Sentinel-1 imagery, GFW Sentinel-2 detections instead](figures/map_app_sentinel2.png)

![Hainan, 18 March 2019: no AIS source, so all detections are "insufficient"; GFW's detections shown as labelled rings](figures/map_app_hainan.png)

## Links that open a view

The page accepts URL parameters, so a teammate can open a specific case:

| Parameter | Effect |
|---|---|
| `bbox=W,S,E,N` | Sets the drawn zone and centres the map on it |
| `date=YYYY-MM-DD` | Searches imagery for that date straight away |
| `scene=<ESA product>` | Selects that acquisition |
| `ais=danish\|gfw-presence\|none` | Chooses the AIS source, when it applies |
| `plan=days,footprints,density` | Turns on the planning layers |
| `reveal=1` | Runs "Reveal hidden vessels" once the acquisition's AIS sources are known |
| `detection=<id>` | Opens that detection's evidence |

For example:

```
http://127.0.0.1:8000/?bbox=7.95,55.30,8.45,55.60&date=2020-09-28&reveal=1
```

## Checks

- **Unit tests:** `npm test` covers area sizes and limits, AIS position at the overpass, status counts per queue, and the day arithmetic.
- **Type-checked build:** `npm run build` builds under strict TypeScript.
- **End to end:** the built app was run against the live backend in headless Chrome, three ways:
  - **North Sea reveal with Danish AIS:** 68 AIS-visible vessels; 85 budget-queue detections, of which 47 matched, 35 unmatched, 1 fixed structure and 2 insufficient. The evidence panel opened for a selected detection.
  - **Hainan reveal:** no AIS source, so 110 budget-queue detections all "insufficient"; 85 GFW detections shown.
  - **No imagery:** a date without imagery showed the "no imagery" message, with the 6-day revisit visible in the day strip.

![A date without imagery: the message and the days that have it](figures/map_app_no_imagery.png)

## Limits

- **One acquisition at a time, from the backend's cache or a fresh job.** A fresh area takes about a minute, mostly the radar window download.
- **Position-level AIS only in Danish waters.** Elsewhere, including the South China Sea, the comparison is cell level (GFW hourly presence), or "insufficient" where GFW heard nothing nearby ([AIS and satellite sources](ais_and_satellite_sources.md)).
- **Detection runs on Sentinel-1 only.** Sentinel-2 detections are GFW's, shown as context.
- **Map tiles come from OpenStreetMap,** and need an internet connection.
- **No user accounts, saving or sharing beyond URL parameters.**
