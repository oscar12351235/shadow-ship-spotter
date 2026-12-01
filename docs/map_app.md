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
2. **Date and acquisition.**
   - **Find imagery** lists the Sentinel-1 acquisitions for that date and area, each with its UTC time and coverage. Their footprints are drawn on the map.
   - A strip of 15 days marks which days have imagery.
   - A date without imagery shows "No imagery available for this date and area", never "no hidden vessels".
3. **AIS at the overpass.**
   - Where an AIS source exists (currently Danish AIS for 28 September 2020), each vessel's report nearest the overpass is shown.
   - Elsewhere the panel says that every detection will be "insufficient AIS information".
   - An optional layer shows Global Fishing Watch (GFW) hourly AIS presence around the overpass hour, as context.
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
   - **Counts:** AIS-visible vessels, detections, and each status.
   - **Queue switch:** the budget queue is the default, with the high-recall queue available.
   - **Layer toggles:** detections, AIS, and GFW detections. GFW's layer is labelled "matched to AIS by GFW", never as an AIS feed.
   - **Evidence panel:** clicking a detection shows its radar patch, status and reason, position, imaging time, model, score, rank and queue, radar contrast, any matched MMSI and distance, and whether the result was computed now or loaded from an earlier run.
   - **Caution:** the backend's text beside unmatched detections stays visible with the results.

![Radar view of the North Sea zone: Sentinel-1 VV backscatter with the detections and AIS on top](figures/map_app_radar.png)

![Hainan, 18 March 2019: no AIS source, so all detections are "insufficient"; GFW's detections shown as labelled rings](figures/map_app_hainan.png)

## Links that open a view

The page accepts URL parameters, so a teammate can open a specific case:

| Parameter | Effect |
|---|---|
| `bbox=W,S,E,N` | Sets the drawn zone and centres the map on it |
| `date=YYYY-MM-DD` | Searches imagery for that date straight away |
| `scene=<ESA product>` | Selects that acquisition |
| `reveal=1` | Runs "Reveal hidden vessels" once the acquisition and AIS are known |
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
- **AIS matching only where a position-level source exists:** Danish AIS for the 2020 North Sea case. GFW provides events and hourly presence as context, not positions at the overpass ([backend](backend.md)).
- **Map tiles come from OpenStreetMap,** and need an internet connection.
- **No user accounts, saving or sharing beyond URL parameters.**
