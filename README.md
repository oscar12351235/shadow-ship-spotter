# SSS: Shadow Ship Spotter

A university machine-learning project that is meant to become a working application.
- **Input:** satellite radar images (Sentinel-1 SAR) of the sea, where ships appear as bright
  points whatever the weather or time of day.
- **Project goal:** detect ships, compare them with timestamped position reports and show the
  matching evidence on an interactive map.
- **The interaction:** start with the AIS-visible picture, then press "Reveal hidden vessels" to
  see what the satellite adds.
- **Target:** fishing activity in the South China Sea, for fisheries authorities deciding where to
  focus limited monitoring.

An unmatched detection does **not** prove illegal fishing, nationality, or a deliberately disabled
transponder. AIS coverage may simply be poor, or the boat too small to carry AIS.

**Full project context** (status, every data source explained, every file explained, decisions,
next steps): [`context.md`](context.md).

## Order of execution (MSc ML group project submission)

The report and both slide decks are in `deliverables/out/` (`report.pdf`, `sales_deck.pdf`,
`quant_deck.pdf`); `python deliverables/build.py` rebuilds them from `deliverables/paper/` and
`deliverables/slides/` (LaTeX, compiled with tectonic). The submission zip also ships the frozen models and the test results
under `data/processed/ml-pilot/v3/`, so steps 0 to 2 need no account.

**0. Install** (Python 3.12 through [uv](https://docs.astral.sh/uv/); Node 18+ for the map).

```sh
./install.sh                     # Windows: .\install.bat
uv sync --locked --extra ml --extra api --all-groups
```

**1. Check the code, with no data (about 2 minutes).**

```sh
uv run --locked --extra ml --extra api pytest   # 148 tests
cd frontend && npm ci && npm test && npm run build && cd ..
```

**2. Run the frozen product on real imagery (internet, no account).**

The first `detect` downloads about 70 MB of radar plus land-cover tiles. A Global Fishing Watch
token in `.env` (`GFW_API_ACCESS_TOKEN`, see `.env.example`) adds AIS presence and GFW layers; it
is optional.

```sh
uv run --locked --extra ml python run.py --online detect \
    --scene S1A_IW_GRDH_1SDV_20200928T171800_20200928T171831_034562_0405EA_F164 \
    --bbox 7.95 55.30 8.45 55.60
uv run --locked --extra ml --extra api python run.py --online serve --port 8000
# open http://127.0.0.1:8000/ and try the Examples
```

**3. Rebuild every model and result from raw data.** Delete the shipped
`data/processed/ml-pilot/v3/` first: each stage refuses to overwrite an existing output (or pass
`--output`). Every input is checked against the digests in `data/splits/`.

| Step | Command | Needs | Time (laptop) |
|---|---|---|---|
| a. Labels | Log in at https://iuu.xview.us/ (free account) and save `validation.csv`, `public.csv`, `ESA_xView3_sceneName_mapping.csv` and the SARFish native-grid labels `GRD_validation.csv` into `data/raw/xview3/` | account | minutes |
| b. Inputs and checks | `uv run --locked --extra ml python run.py --online pilot grd-alignment` | a; downloads 45 radar windows (3.3 GB) | download-bound |
| c. Benchmark and v3 trees | `uv run --locked --extra ml python run.py pilot candidate-grd` | b | about 11 min |
| d. CNN, blend and queue cut-offs (validation only) | `uv run --locked --extra ml python run.py pilot chip-ranker` | c | about 18 min |
| e. Single final test, 131 acquisitions | `uv run --locked --extra ml python run.py --online pilot public-test` | a, d; downloads 9 GB | 1 h 48 min the first time |
| f. Confidence intervals and drivers | `uv run --locked --extra ml python run.py pilot public-explain` | e | about 20 min |

The outputs, and the documents that explain them:

| Step | Outputs (under `data/processed/ml-pilot/v3/`) | Explained in |
|---|---|---|
| b, c | `grd-alignment/`, `candidate-grd/` | [GRD training data](docs/grd_candidates.md) |
| d | `chip-ranker/` | [chip ranker](docs/chip_ranker.md) |
| e | `public-test/` | [public test](docs/public_test.md) |
| f | `public-explain/` | [drivers and uncertainty](docs/model_drivers_and_uncertainty.md) |

The xView3 labels cannot be redistributed, which is why step 3a is manual. `.env` (secrets) and
`data/raw/` are never included in the repository or the zip.

## Using the data layer

After installation, run `uv run python run.py --help`. The default is offline.
With the corresponding raw files installed, these commands load real inputs:

```sh
uv run python run.py training xview3 --split validation
uv run python run.py training gfw-tiles --split test
uv run python run.py scenes --date 2019-03-18 --zone 110.42 18.42 110.48 18.48
```

The [data-layer guide](docs/data_layer.md) includes the source inventory, enforced compatibility
matrix, configuration, archived scene review, live checks and offline replay. The review returns
input evidence and AIS coverage limitations.

## Run the ML pilot

With the pinned xView3 data installed, these commands run the Lagos radar detector and the
three-scene classifier comparison. Both work offline once their dependencies are installed.

```sh
uv run --locked --extra ml python run.py pilot lagos
uv run --locked --extra ml python run.py pilot classifiers
```

Outputs include a candidate table, a scene overlay, a record of misses, two frozen classifiers
and their per-chip predictions. [Original pilot results and scoring rules](docs/ml_pilot.md)

The revised candidate stage raised full-scene Lagos recall from 47.0% to 97.6%. On fresh
Lagos and Adriatic radar windows it reached 85.0% and 50.0%. The review queues and measured
alert workloads are available for the next modelling round. [Run the revised detector and inspect its results](docs/candidate_stage.md)

Models can now train on the radar product the application reads. Planetary Computer serves 45
of the 50 reviewed xView3 acquisitions as the identical GRD products. Their native-grid labels,
calibration and corrected geolocation (median 5.5 m) are checked in
[GRD training data](docs/grd_candidates.md). A ranker trained on 29 of those acquisitions
needed 33 additional alerts per 100 km² for 95.4% recall on five untouched acquisitions,
against 121 for the same recipe trained on Lagos alone.

```sh
uv run --locked --extra ml python run.py --online pilot grd-alignment   # fetch inputs, run checks
uv run --locked --extra ml python run.py pilot candidate-grd            # ranking comparison
```

The first end-to-end "reveal" runs on the North Sea overpass of 28 September 2020. It matches
radar detections to Danish AIS, correcting the radar offset of moving ships, and masks GFW's
mapped offshore structures. It shows the result on a local map:
[North Sea reveal](docs/north_sea_reveal.md).

```sh
uv run --locked --extra ml python run.py --online pilot reveal-north-sea  # writes index.html
```

A CNN on 320 m radar patches now rescores v3's candidates. It halves the review workload at
equal recall ([chip ranker](docs/chip_ranker.md)). One command turns any Planetary Computer
GRD product and box into GeoJSON for the map application ([inference](docs/inference.md)):

```sh
uv run --locked --extra ml python run.py pilot chip-ranker
uv run --locked --extra ml python run.py --online detect --scene <ESA product name> --bbox W S E N
```

On 131 untouched xView3 public acquisitions (11,751 reviewed vessels), the chip ranker needed
33–42% fewer alerts than v3 at equal recall ([fresh test](docs/public_test.md)).

The map application talks to a small backend (scene discovery, detection jobs, AIS and GFW
context). Its endpoints are listed in [backend](docs/backend.md):

```sh
uv sync --locked --extra ml --extra api --all-groups
uv run --locked --extra ml --extra api python run.py --online serve --port 8000
```

The map is a React app in `frontend/`. Build it once (`cd frontend && npm install && npm run
build`), start the backend as above, and open http://127.0.0.1:8000/. Its flow and URL
parameters are in [map application](docs/map_app.md).

## Where the project is now (2026-12-01)

- ✅ **Step 2 (data foundation):**
  - training/evaluation data downloaded and validated: xView3-SAR scenes and labels, SSDD, GFW
    detection tiles;
  - satellite imagery access for the South China Sea proven (Planetary Computer, no account);
  - GFW's AIS-matched detections available as a comparison layer.
- ✅ **Position-source investigation:** LSEG Workspace returned selected-vessel historical
  reports and a dated commercial-fleet snapshot. Historical area coverage in the South China
  Sea remains unknown.
- The versioned pilot split and native chip readers work for training and evaluation. The
  archived Hainan scene can be reviewed by date and viewport. Its native DN preview still needs
  validated calibration before use by a model trained on xView3 dB imagery.
- The Lagos detector found 232 of 277 reviewed vessels within its scored water area. The
  image-feature classifier and small CNN have both been evaluated on the held-out North Sea
  scene. Regional inference, AIS matching and the map UI remain open.

## Setup

- macOS/Linux: `./install.sh`
- Windows: `.\install.bat`

Both run `uv sync --python 3.12 --all-groups` and require [uv](https://docs.astral.sh/uv/).

Local secrets (e.g. the LSEG app key) go in a git-ignored `.env`; see `.env.example`.

## Where to find things

| You want to know… | Read |
|---|---|
| Everything, from scratch | [`context.md`](context.md) |
| Running `run.py`, what each loader file does, and next steps | [Markdown walkthrough](docs/data_loader_walkthrough.md) · [Plain text](docs/data_loader_walkthrough.txt) |
| How the loaders work together and how to explain them to teammates | [Flowcharts (PDF)](docs/data_loader_flowchart.pdf) · [Team presentation (PowerPoint)](docs/data_loader_presentation.pptx) |
| The React map: running it, the reveal flow, links to specific cases | [`docs/map_app.md`](docs/map_app.md) |
| The HTTP backend for the map, and what the GFW API provides | [`docs/backend.md`](docs/backend.md) |
| Where AIS comes from (Danish archive on demand, GFW presence at cell level), and how often satellites look | [`docs/ais_and_satellite_sources.md`](docs/ais_and_satellite_sources.md) |
| Why few detections match AIS in some places, and what the detector is evaluated against instead | [`docs/evaluating_detections.md`](docs/evaluating_detections.md) |
| What drives the model's predictions, and confidence intervals on the test results | [`docs/model_drivers_and_uncertainty.md`](docs/model_drivers_and_uncertainty.md) |
| Detections for any product and box, and the GeoJSON contract for the app | [`docs/inference.md`](docs/inference.md) |
| The fresh, untouched test of all rankers on the xView3 public partition | [`docs/public_test.md`](docs/public_test.md) |
| The CNN ranker on candidate patches and how it compares with v3 | [`docs/chip_ranker.md`](docs/chip_ranker.md) |
| Radar detections matched to AIS on one real overpass, with the map | [`docs/north_sea_reveal.md`](docs/north_sea_reveal.md) |
| Training on Planetary Computer GRD: label alignment, geolocation, calibration, ranking | [`docs/grd_candidates.md`](docs/grd_candidates.md) |
| Which historical AIS reports overlap real radar pixels, and how to review the Hainan scene | [AIS field check and blind radar review](docs/archived_ais_and_radar_review.md) |
| Loading policy, verified workflows and product compatibility | [`docs/data_layer.md`](docs/data_layer.md) |
| What each data source contains, what it is for, whether it is useful, licences | [`docs/data_sources.md`](docs/data_sources.md) |
| What was checked on each dataset and the results | [`docs/validation_results.md`](docs/validation_results.md) |
| What the map and "Reveal hidden vessels" need, and realistic demo routes | [`docs/map_reveal_data_assessment.md`](docs/map_reveal_data_assessment.md) |
| Whether LSEG Workspace (Eikon) can supply AIS | [`docs/lseg_shipping_access_assessment.md`](docs/lseg_shipping_access_assessment.md) |
| Data folder layout and exact reproduction commands | [`data/README.md`](data/README.md); registry [`data/sources.json`](data/sources.json) |
| A visual look at the data | [`notebooks/01_data_inspection.ipynb`](notebooks/01_data_inspection.ipynb), [`docs/figures/`](docs/figures/) |

**Rules for data and secrets:**
- Large data lives in `data/raw/` and `data/processed/` and is never committed.
- xView3 requires a personal account; its signed download links must never be committed or shared.
- LSEG data samples are licensed and stay local.

## Common commands

```bash
uv run pytest          # unit tests
uv run black .         # format
uv run ruff check .    # lint
uv run mypy src        # type-check
```
