# Shadow Ship Spotter data loader

Use the loader to ask either **“What image and label should my model train on?”** or **“What evidence do we have for this satellite acquisition?”** Both workflows return the source of their data and the limits of its coverage. [Loader flowcharts (PDF)](data_loader_flowchart.pdf) · [Team presentation (PowerPoint)](data_loader_presentation.pptx) · [Plain-text edition](data_loader_walkthrough.txt)

## Run it

From the repository root, with `uv` installed, run the installer for your platform. Both installers create the Python 3.12 project environment and install its dependencies.

| Platform | Command |
| --- | --- |
| Windows PowerShell | `.\install.bat` |
| macOS or Linux | `./install.sh` |

**On a fresh clone**, find a real acquisition using the tracked scene inventory.

```sh
uv run python run.py scenes --date 2020-09-28 --zone 4 55 8 57
```

The four coordinates are west longitude, south latitude, east longitude and north latitude, in degrees. The result includes the North Sea xView3 scene `fc2f57371370c521v`.

**With xView3 imagery and annotations installed**, inspect one reviewed validation sample.

```sh
uv run python run.py training xview3 --split validation
```

The CLI prints a JSON summary of an 80 × 80 patch in two radar channels, VV and VH. It includes the label, acquisition time, split, valid pixel count and source files. In Python, `TrainingSet.read()` returns the pixel array itself.

### Why running the file by itself stops

The original `run.py` printed a demo table. The current file calls the command parser in the package. These two observed errors happen at different points. [Entry point](../run.py) · [Command parser](../src/shadow_ship_spotter/cli.py)

| Message | Cause | How to run it |
| --- | --- | --- |
| `ModuleNotFoundError: No module named 'shadow_ship_spotter'` | The shell's Python belonged to another project's environment. | Run `uv run python run.py --help` from the repository root. |
| `the following arguments are required: command` | The package loaded and the parser is waiting for a workflow. | Supply one of the four commands below. |

| Command | What you get |
| --- | --- |
| `scenes` | Actual acquisitions whose published footprint or indexed raster extent intersects the date and area. |
| `window` | A summary of specified radar bands and a pixel window on an exact acquisition and product. |
| `training` | A fixed sample, its labels and the partition counts. |
| `study` | A dated scene review with imagery, sampled position reports and a published comparison. |

Append `--help` to any command to see its parameters. In PyCharm, select the repository's `.venv` as the interpreter, use the root `run.py` as the script, and enter, for example, `training xview3 --split validation` in **Script parameters**. The CLI prints JSON and exits.

### Sharing the repository

Commit `ce6a8fb` on `main` includes the CLI, loader modules, inventory and training manifest. The North Sea inventory example works after setup. Large datasets, downloaded windows and licensed exports live outside Git. Each teammate acquires the raw data needed for pixel-based examples using their own authorised access. [Acquisition instructions](../data/README.md)

## What was built

**Training.** Classical models and neural networks can use the same pixels, targets and fixed splits. Samples with the same known Sentinel acquisition group stay together across releases. The three local xView3 scenes contain 2,280 manually reviewed annotations. Another 27 AIS-only annotations are available as a separate weak-label product. SSDD crops have unknown parent scenes and form a separate benchmark. [Training manifest](../data/splits/training-v1.json)

**Scene review.** A date and area identify candidate acquisitions. For a selected scene and product, the loader checks the footprint, reads a georeferenced preview, filters historical vessel-position reports around acquisition time and loads Global Fishing Watch (GFW) predictions for comparison. It prefers suitable local pixels. Each replacement piece must satisfy the requested scene, band, grid and product. [Provider policy](../data/loading.toml)

**A real result.** In the tested Hainan viewport on **18 March 2019**, both radar bands were available. GFW had **six published predictions** in the viewport. The selected LSEG export returned **zero position reports** in the queried interval. The export sampled selected vessel identifiers and its area-wide AIS reception was unknown. The study returned `model=not_run` and `matching=insufficient_ais_information`. The 79 offline tests cover source selection, coverage, caching and consumer behaviour. [Verification and source inventory](data_layer.md)

To replay that review offline, use a checkout with the archived scene metadata, georeferenced preview cache, regional GFW extract and named LSEG export. The map area is larger than the 80 × 80 preview. The six published rows refer to the whole viewport. [Data setup and archive locations](../data/README.md)

```sh
uv run python run.py --no-online study --date 2019-03-18 --bbox 110.42 18.42 110.48 18.48 --scene S1B_IW_GRDH_1SDV_20190318T104813_20190318T104842_015408_01CDA6_F3BE --product s1-grd-dn
```

## What each loader file does

All 16 modules live under `src/shadow_ship_spotter/data/`.

| File | Responsibility |
| --- | --- |
| [training.py](../src/shadow_ship_spotter/data/training.py) | Verifies pinned inputs and assembles xView3 radar chips, GFW training tiles or SSDD images with labels, split and provenance. |
| [study.py](../src/shadow_ship_spotter/data/study.py) | Combines scene discovery, image preview, position reports and GFW comparison. Reports footprint coverage, valid preview pixels and each layer's outcome. |
| [catalog.py](../src/shadow_ship_spotter/data/catalog.py) | Finds acquisitions that intersect a UTC interval and geographic area, using local metadata and optional Planetary Computer catalogue queries. |
| [imagery.py](../src/shadow_ship_spotter/data/imagery.py) | Resolves exact band and pixel-window requests from xView3, verified crops, cached windows and permitted remote reads. Preserves units and missing-data masks. |
| [geo.py](../src/shadow_ship_spotter/data/geo.py) | Converts longitude and latitude to raster rows and columns using a map projection or ground control points. |
| [observations.py](../src/shadow_ship_spotter/data/observations.py) | Filters named LSEG historical exports by area and report time. Merges identical reports, keeps their sources, flags conflicts and describes the sample queried. |
| [search_exports.py](../src/shadow_ship_spotter/data/search_exports.py) | Reads dated Search and registry exports. Keeps vessel identities tied to their lookup date and positions tied to their individual report times. |
| [lseg.py](../src/shadow_ship_spotter/data/lseg.py) | Supports the Workspace probe with desktop connection discovery, response parsing, identifier and coordinate validation, and time-bounded interpolation for diagnostics. |
| [reference.py](../src/shadow_ship_spotter/data/reference.py) | Reads GFW predictions and matching categories for a scene and area, checks release lineage, and supplies whole-scene lookup candidates to the LSEG probe. |
| [ssdd.py](../src/shadow_ship_spotter/data/ssdd.py) | Parses SSDD annotations and official split lists, compares COCO and VOC boxes, and hashes images to check for duplicates. |
| [contracts.py](../src/shadow_ship_spotter/data/contracts.py) | Defines validated scene IDs, UTC intervals, geographic bounds, pixel windows, provider settings, result states and source records. |
| [compatibility.py](../src/shadow_ship_spotter/data/compatibility.py) | Defines allowed substitutions and complementary products. A calibrated xView3 backscatter request rejects raw radar numbers even when their arrays have the same shape. |
| [storage.py](../src/shadow_ship_spotter/data/storage.py) | Publishes completed files and extracted directories atomically. Stores verified raster windows in SQLite for reuse by overlapping requests. |
| [http.py](../src/shadow_ship_spotter/data/http.py) | Handles timeouts, bounded retries, rate limits and access failures. Error messages keep request URLs and credentials private. |
| [download.py](../src/shadow_ship_spotter/data/download.py) | Streams larger archives to disk, checks sizes and digests, and resumes eligible interrupted transfers. |
| [\_\_init\_\_.py](../src/shadow_ship_spotter/data/__init__.py) | Marks the directory as a Python package. The file is empty. |

## Next steps

**1 December 2026 update.** The team has completed the first two milestones below. The [ML pilot guide](ml_pilot.md) gives the commands, Lagos overlay and North Sea evaluation results.

1. **Build the Lagos scene-level baseline.** Run a constant false alarm rate (CFAR) detector on calibrated VV/VH data. Save candidates and an overlay against reviewed labels. Record the valid sea area used to score misses and false alarms.
2. **Compare classifiers on the same chips.** Fit an image-feature classifier and a small convolutional neural network on Lagos, tune on the Adriatic, then evaluate the frozen pipelines on the North Sea. Report chip classification and full-scene detection separately. Three scenes support a pilot.
3. **Validate South China Sea inputs.** Check radar calibration and geographic alignment against the xView3 model domain. Obtain independently reviewed regional examples and establish historical position coverage and display rights.
4. **Connect one historical scene to the map.** Support date and area selection, show available position reports, then reveal versioned model detections with their patches, scores and timestamps. Use “insufficient AIS information” when the evidence cannot support a match decision.
