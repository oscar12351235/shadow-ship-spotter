# Backend for the map application

A thin HTTP layer over the verified pieces: scene discovery, `run.py detect` and the AIS and Global Fishing Watch (GFW) adapters. The React app talks only to this API. Every detection result is the GeoJSON contract in [inference](inference.md).

```sh
uv sync --locked --extra ml --extra api --all-groups
uv run --locked --extra ml --extra api python run.py --online serve --port 8000
# then open http://127.0.0.1:8000/docs for the interactive API reference
```

`--online` lets the server resolve new products and fetch new radar windows. Without it, only products and windows already on disk work. Browser requests are allowed from the Vite and React development ports (5173, 3000).

## Endpoints

| Method and path | Purpose |
|---|---|
| `GET /api/health` | Models available, AIS providers, whether the GFW token is set |
| `GET /api/scenes?date=YYYY-MM-DD&bbox=W,S,E,N[&end=YYYY-MM-DD]` | Acquisitions intersecting the box that day, or over a range of up to 31 days. Each has its footprint (simplified GeoJSON) and the fraction of the box it covers. `detectable` marks Planetary Computer GRD products. An empty list carries "No imagery available for this date and area." |
| `POST /api/detections` `{scene, bbox, ais: "none" \| "danish", chips}` | Queue a detection (202). Returns the job, or an immediately finished cached job for a repeated request |
| `GET /api/jobs/{id}` | `queued`, `running`, `done` or `failed`, the current stage, the result URL and any error |
| `GET /api/detections/{key}` | The GeoJSON result (`sss-detections/1`) |
| `GET /api/detections/{key}/radar.png` | The zone's VV radar image (RGBA PNG, transparent outside the acquisition); its bounds are in `metadata.radar_overlay` |
| `GET /api/ais?scene=...&bbox=...&source=danish` | AIS positions within ±30 minutes of the overpass, in the provider-neutral contract, for the layer shown before "Reveal". Without a source it answers `available: false` and "insufficient AIS information" |
| `GET /api/context/gfw-events?bbox=...&start=...&end=...&kinds=fishing,gaps` | GFW AIS-derived events (at most 31 days), as context |
| `GET /api/context/gfw-presence?bbox=...&start=...&end=...` | GFW hourly AIS presence in 0.01° cells by flag (at most 7 days), as context |
| `GET /api/context/gfw-status` | Which GFW features answer now |

**How detection jobs run.** One job runs at a time, because a job uses the CPU and several GB of memory. The stages a job reports are:

1. resolving product;
2. fetching radar window;
3. calibrating and masking water;
4. searching radar peaks;
5. scoring candidates;
6. matching AIS (only when AIS is requested);
7. writing results.

Results are cached under `data/processed/detections/api/`, keyed by product, box, AIS source, patch option and model digest. Identical requests share one job.

**Measured on 1 December 2026:**

| Request | First run | Result |
|---|---|---|
| Hainan box | 10 s (window already on disk) | 171 detections; all 85 GFW predictions with a detection within 200 m |
| North Sea box with Danish AIS | 14 s | 196 detections, 65 matched |

Repeated requests return the cached result at once. A new area adds the window download, about 70 MB.

## Global Fishing Watch: what the token gives today

We checked the API with the project token on 1 December 2026:

| Feature | Status | Use |
|---|---|---|
| Events (fishing, AIS gaps, encounters, loitering, port visits) | Answers; e.g. 75,271 fishing events in the South China Sea in March 2019 | Context layer. Each event is a multi-hour episode with one representative position, not a position at the overpass, so it is never matched within 300 m |
| AIS presence, hourly, 0.01°, by flag | Answers; 729 records in the North Sea window on 28 September 2020 | Context layer, and the basis for future AIS-reception evidence |
| AIS presence by individual vessel | 404, "temporarily unavailable because of infrastructure constraints and an upstream data dependency issue" | Would allow coarse vessel-level matching |
| Per-position vessel tracks | No public endpoint answered | Would allow the 300 m matcher in the South China Sea |
| Vessel identity search | Answers | Names and flags for MMSIs |

The South China Sea finding: GFW's AIS presence recorded 7 hourly cell records in the Hainan box over all of March 2019, and none on the overpass day. On that one day our detector found 171 candidates and GFW's own radar model found 85 vessels, 84 of which it could not match to AIS. Historical AIS there is effectively absent, so "insufficient AIS information" is the correct status, not "unmatched".

Matching in the South China Sea therefore still needs position-level AIS: the paused per-vessel presence, a track endpoint, or another provider. Any such source plugs in through the AIS contract in [inference](inference.md).

The token is read from `GFW_API_ACCESS_TOKEN` in `.env` and is never logged or returned. Requests send an explicit User-Agent, because the gateway rejects Python's default one with Cloudflare error 1010.

## Tests

`tests/test_api.py` drives every endpoint through FastAPI's test client, with fake detection and discovery. It covers:

- the job lifecycle, stages and caching;
- failures, which are reported rather than raised;
- validation and path safety;
- the AIS "insufficient" answer;
- CORS;
- the GFW event and presence parsing.

The tests skip if the `api` extra is not installed. The live calls above were run against the real server.
