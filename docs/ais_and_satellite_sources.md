# AIS and satellite sources: what we can get, and how often

The comparison at the heart of the project needs AIS at the moment of each radar image, and images often enough to be useful. These are the findings of 2 December 2026, and what the application now does with them.

## AIS: what the application uses

| Source | Level | Where and when | Access |
|---|---|---|---|
| **Danish Maritime Authority archive** | Vessel positions, interpolated to each pixel row and matched within 300 m after motion correction | Danish waters, the Skagerrak, the Kattegat, the western Baltic and the eastern North Sea, from March 2006 to three days ago | Public, no login; read on demand |
| **Global Fishing Watch (GFW) hourly AIS presence** | 0.01° cells with AIS presence in the overpass hour; no vessel identities | Worldwide, from 2017 to about five days ago, satellite and terrestrial AIS | The project's GFW token (non-commercial use) |
| None | Every detection "insufficient AIS information" | Everywhere | — |

After choosing an acquisition, the map lists the sources that apply, best first, and the user picks one.

### Cell-level comparison with GFW presence

GFW publishes, for each hour, the 0.01° cells in which it heard at least one AIS-transmitting vessel. The cell-level comparison works like this:

- **Matched (cell level):** a cell with presence in the overpass hour lies within the cell's half-diagonal plus 350 m of the detection. That is about 990 m at 55° N and 1,120 m at 18° N. Some AIS vessel was there that hour, not necessarily this one.
- **Unmatched:** no such cell that close, but presence within 20 km that hour. This shows AIS was being received nearby.
- **Insufficient AIS information:** no presence within 20 km.
- **Fixed structure:** unmatched detections beside mapped infrastructure, as at position level.

**Check against position-level matching.** We compared it with the position-level matcher on two North Sea acquisitions with Danish AIS. The first is 28 September 2020 (196 detections); the settings were chosen on it:

| Choice | Position-matched also cell-matched | Position-unmatched called cell-matched |
|---|---|---|
| Overpass hour, about 1 km (adopted) | 63 of 65 | 36 of 122 |
| Overpass hour, 500 m | 48 of 65 | 32 of 122 |
| Overpass hour, 1.5 km | 63 of 65 | 46 of 122 |
| ±1 hour, 1.5 km | 63 of 65 | 58 of 122 |

The second, untouched acquisition is Sentinel-1D on 24 November 2026 (219 detections). With the adopted setting:

- 45 of 48 position-matched detections were cell-matched, and 53 of 158 position-unmatched detections were called cell-matched.
- Of the 115 cell-unmatched detections, 105 were unmatched at position level, 7 insufficient, and 3 matched.

Over both dates, 108 of 113 AIS-matched detections were cell-matched, and 5 of 211 cell-unmatched detections had an AIS match.

**Correction (2 December 2026): this agreement does not hold for moving traffic.** Off Pingtan, GFW matched 37 vessels to AIS vessel by vessel, and the cell-level comparison matched only 19 of them. The North Sea checks agreed because many of their vessels were moored or slow. Cell-level "unmatched" therefore overstates dark vessels where traffic moves. The application now takes GFW's vessel-level match wherever GFW's radar model saw the same vessel ([evaluating detections](evaluating_detections.md)).

**GFW's coordinates are cell centres.** All 59 vessels that Danish AIS showed stationary in the overpass hour of 28 September 2020 fell inside a presence cell when the coordinates are read as centres; 43 did when read as lower-left corners.

**Presence is sparser than raw AIS.** In that hour GFW recorded 14 cells in the box, where Danish AIS had 8,414 reports from about 75 vessels. A moving vessel may therefore appear in fewer cells than it crossed, so the comparison is limited to the overpass hour.

The result panel says the comparison is cell level. A detection's evidence shows the distance to the nearest presence cell.

**What presence looks like in the South China Sea:**

- **Busy waters:** presence is dense. Off Hong Kong and the Pearl River estuary GFW recorded 297–400 cells in each Sentinel-1D overpass hour in November 2026. Off Vung Tau (southern Vietnam) the counts were 176–391.
- **The Hainan box:** 0–2 cells per overpass hour in November 2026, and none on the 2019 overpass day. Detections there remain "insufficient", which is the honest answer.

**Pearl River estuary, Sentinel-1D, 27 November 2026** (41 × 33 km, 52 s for a first reveal):

- 470 presence cells inside the box in the overpass hour.
- Of 645 budget-queue detections, 512 were matched at cell level and 133 unmatched.
- The strongest unmatched detections lie 1.1–1.2 km from the nearest presence cell, just beyond the radius.

![Pearl River estuary, 27 November 2026: Sentinel-1D radar with GFW presence cells (purple) and detections matched (blue) or unmatched (orange) at cell level](figures/map_app_cell_level.png)

### Danish AIS for any day, read on demand

The archive holds one CSV per day of every message received in and around Danish waters. Recent days are about 2.9 GB of CSV in a 0.6 GB zip. The layouts are:

- monthly zips `YYYY/aisdk-YYYY-MM.zip` for 2006–2023, up to about 17 GB, with one CSV per day;
- daily zips `YYYY/aisdk-YYYY-MM-DD.zip` from 2024 to 26 February 2025;
- daily zips `aisdk-YYYY-MM-DD.zip` since then, published about three days after the day.

Rows are in time order: all 10.2 million rows of 28 September 2020 were checked. The backend (`data/danish_ais.py`) works like this:

1. It finds the day's member in the zip's central directory, including zip64 for the monthly files.
2. It streams the member with HTTP range requests, decompressing as it arrives.
3. It skips 16 MB blocks that end before the overpass window without parsing them.
4. It parses the blocks inside the window and stops at the first block past it.
5. It keeps only Class A and B positions inside the box (plus 0.2°) within ±30 minutes, as Parquet with a JSON receipt (archive URL, ETag, member, CRC32, bytes read). When a member is read to its end, its length and CRC32 are verified.

**Checks:**

- **Same positions as the pinned file:** streaming 28 September 2020 from the 2020 monthly zip gave exactly the 12,488 reports from 76 vessels of the pinned day file. It took 4 minutes for that evening overpass, reading 1.37 of 1.82 GB of CSV.
- **A recent morning pass:** for Sentinel-1D on 24 November 2026 (05:40 UTC), the first reveal took 106 s, including the radar window download. It read 709 MB of the day's 2.75 GB of CSV and kept 10,598 reports from 61 vessels. The result: 219 detections, 48 matched, 158 unmatched and 13 insufficient, with 52 vessels positioned at imaging time.

The first reveal of a Danish acquisition therefore takes a few minutes longer. Later reveals use the extract on disk.

### Sources checked and not used

| Source | Finding (2 December 2026) |
|---|---|
| aisstream.io (free global live AIS) | Shuts down on 31 December 2026, and new API keys can no longer be created |
| GFW per-vessel presence and tracks | Per-vessel presence answers 404 ("temporarily unavailable"); no public track endpoint |
| Norwegian Coastal Administration and BarentsWatch | Norwegian waters only. The open download covers ships over 45 m within 12 nm; the full archive and the historic API need registration |
| NOAA MarineCadastre | US waters only |
| Commercial archives (Spire Maritime/Kpler, and others) | Global position-level history, paid. Some universities license it: Stanford's library offers Spire's 2018–July 2024 global vessel points to its members |

**Position-level AIS for the South China Sea** therefore needs one of:

- a university licence for a commercial archive (ask the library about Spire Maritime or Kpler historical AIS);
- GFW restoring per-vessel presence;
- a paid provider.

No free, global live stream remains after aisstream.io closes, so recording our own AIS around predicted overpasses is no longer a free option.

## Satellite revisit

### Sentinel-1: back to two satellites

Sentinel-1B failed in December 2021, leaving one satellite (a 12-day repeat) until Sentinel-1C began delivering in 2025. Sentinel-1D was launched on 4 November 2025.

Planetary Computer now serves Sentinel-1C and 1D GRD. Between 15 November and 1 December 2026 it listed 88 Sentinel-1C and 178 Sentinel-1D products over the South China Sea, and none from 1A. The application handles them unchanged.

Acquisition days, counted from the Planetary Computer catalogue:

| Box | Mar–Apr 2019 (1A + 1B) | Sep–Oct 2025 (1A + 1C) | Sep–Oct 2026 (1C + 1D) |
|---|---|---|---|
| Hainan (110.2–110.7° E, 18.2–18.6° N) | 9 of 61 days | 13 | 10 |
| North Sea demo box | 37 | 40 | 41 |
| Spratlys (114–114.5° E, 9.5–10° N) | 0 | 0 | 0 |

Over the South China Sea (105–122° E, 0–25° N) in September and October 2026:

- 1,195 of 1,700 half-degree cells were imaged at least once, and 687 at least eight times.
- Coasts are imaged every few days: southern Vietnam 15 days, west of Manila Bay 20, Hong Kong 9, Scarborough Shoal 9.
- The open sea around the Spratlys and Paracels is not imaged at all: Sentinel-1's observation plan does not cover it.

### Sentinel-2 optical detections, where Sentinel-1 does not look

GFW publishes vessel detections from Sentinel-2 optical imagery as well as from Sentinel-1, both per day and 0.01° cell, with whether GFW matched each detection to AIS. Sentinel-2 images by day and needs clear skies, but it covers the open sea that Sentinel-1 skips. In October 2026:

| Area | Sentinel-1 detection days (GFW) | Sentinel-2 detection days (GFW) |
|---|---|---|
| Spratlys (114–115.5° E, 9–11° N) | 0 | 10 (400 cell-days, 22 matched to AIS) |
| Paracels (111–113° E, 15.5–17.5° N) | 0 | 13 (209 cell-days, 93 matched) |
| Hainan box | 5 | 5 |

**In the map:**

- **Day strip:** a purple dot marks days with Sentinel-2 detections, beside the outlined days that have Sentinel-1 radar.
- **"Other satellite looks":** toggles that show GFW's Sentinel-2 and Sentinel-1 detections for the chosen day, as 0.01° cells. A filled cell means GFW did not match the detection to AIS.

These are GFW's detections and AIS matching, shown as context and labelled as such, not this application's detections.

![Spratly Islands, 13 November 2026: no Sentinel-1 imagery, but 38 cells of GFW Sentinel-2 detections; the day strip marks the Sentinel-2 days](figures/map_app_sentinel2.png)

### Checked and not integrated

- **VIIRS night-light detections:** the GFW token answers 403 for every VIIRS dataset name tried.
- **NISAR (L-band radar):** provisional products have been public through NASA's Alaska Satellite Facility since 20 July 2026, for acquisitions from 17 June 2026, with an Earthdata login. Using it would need a new detector validated on L-band imagery. We have not checked how often it images the open South China Sea.
- **Our own Sentinel-2 detector:** possible, since Planetary Computer serves Sentinel-2 L2A, but it is a new model with its own labels and validation.

## What you need to do

- **Nothing,** for Danish AIS and GFW presence: the archive is public and the GFW token is already in `.env`.
- **For position-level AIS in the South China Sea:** ask the university library whether it licenses Spire Maritime (Kpler) or another historical AIS archive. Any such source plugs into the provider-neutral AIS contract in [inference](inference.md).
- **Optional:** a NASA Earthdata login, if NISAR is to be explored.

## Sources

- Danish Maritime Authority AIS archive: [dma.dk AIS data](https://www.dma.dk/safety-at-sea/navigational-information/ais-data), files at `https://s3.eu-central-1.amazonaws.com/aisdata.ais.dk/`
- [GFW 4Wings API](https://globalfishingwatch.org/our-apis/documentation/docs/v3/4wings): presence, SAR and Sentinel-2 datasets
- [aisstream.io documentation](https://aisstream.io/documentation): the shutdown notice
- [Kystverket access to AIS data](https://kystverket.no/en/navigation-and-monitoring/ais/access-to-ais-data)
- [Stanford GSB library: Spire Maritime historical vessel points](https://libguides.stanford.edu/blogs/library/new/14145/new-resource-spire-maritime-historical-vessel-points)
- [Planetary Computer Sentinel-1 GRD](https://planetarycomputer.microsoft.com/dataset/sentinel-1-grd)
- [NASA Earthdata: Sentinel-1D at ASF](https://www.earthdata.nasa.gov/data/catalog/asf-sentinel-1d-dp-grd-high-1)
- [ASF NISAR availability](https://nisar-docs.asf.alaska.edu/availability-overview/)
