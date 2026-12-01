# Historical AIS access and radar comparison

On 25 November 2026 we checked two distinct acquisitions. The Hainan case has a verified published comparison and a review packet. The North Sea case has observed AIS reports at the time of a locally available radar scene. Each result applies to its own geography.

## Hainan · 18 March 2019

Sentinel-1B acquired `S1B_IW_GRDH_1SDV_20190318T104813_20190318T104842_015408_01CDA6_F3BE` between 10:48:13.428734 and 10:48:42.437452 UTC. The viewport spans 110.42–110.48°E and 18.42–18.48°N. The selected LSEG export returned zero position reports in the acquisition interval expanded by 30 minutes on either side. Its area-wide reception remains unknown. [Existing access measurements](lseg_shipping_access_assessment.md)

**HiFleet.** The publisher lists a March 2019 South China Sea product containing vessel identifiers, position times, coordinates and message sources. We opened the actual example linked on that listing. The workbook contains 1,029 reports from seven identifiers on **19 August 2020**, at 113.658–113.724°E and 22.055–22.095°N. The timestamp cells have no timezone. Both the date and location rule out use for this overpass. The Hainan report count from HiFleet remains unknown. The local workbook and source receipt are under `data/raw/hifleet/`. MarineTraffic documents a separate historical area query that requires a contract-specific key. Its coverage and our access for this scene are unverified. [HiFleet product and sample](https://www.hifleet.com/datamart/35.html) · [MarineTraffic historical area queries](https://servicedocs.marinetraffic.com/tag/Vessel-Historical-Track/)

### Review the satellite evidence

Give a teammate just the [blind radar review PDF](figures/hainan_blind_review.pdf). For each of the 12 sites they can record a visible vessel-like feature, none visible, or uncertain. The record sheet on page 7 accepts pixel locations, confidence and image evidence. Keep the [analyst’s sampling key](../data/inventory/hainan_20190318_review_key.csv) separate until their judgements are recorded.

The pinned GFW release contains **six predictions in this viewport**. The publisher classified all six as `unmatched` in its own AIS comparison. Six review patches contain one of those published points. Six other patches were sampled in the viewport, with no published point in the patch against the **full 461-row scene**. These latter patches could still contain vessels. The sample selection did not use project model outputs. Independently score patches first, then compare their marked locations with the key. The deliberately balanced sample supports visual review. It cannot estimate vessel prevalence or the detector’s whole-scene accuracy. [Paolo et al., GFW analysis release, CC BY 4.0](https://doi.org/10.6084/m9.figshare.24309475) · [Research methods](https://doi.org/10.1038/s41586-023-06825-8)

Each patch contains 128 × 128 valid native digital numbers in both VV and VH. Ground-to-pixel placement used the exact parent acquisition and its 231 WGS84 control points. The two checksum-verified crop bands agreed with the independently cached native measurement over the existing 80 × 80 overlap, including their masks. The PDF displays `20 × log10(DN)` with one 2nd–99.7th percentile stretch per band across the packet. It is a brightness rendering. Geographic placement retains the uncertainty of the parent control points. All patch centres lie in the viewport. Six patches extend over its edge to provide context. Contains modified Copernicus Sentinel data (2019), via Microsoft Planetary Computer. [Sentinel-1 GRD collection](https://planetarycomputer.microsoft.com/dataset/sentinel-1-grd)

**Reproduction.** The key records the exact parent pixel rectangle for each site, in column, row, width, height order, and the published point’s pixel coordinates where applicable. Sites were selected and shuffled with NumPy’s PCG64 seed `20190318`. Run `uv run python run.py window --help` for the native-window reader and use `--product s1-grd-dn --pixel-only` with the exact scene and rectangle to re-read the verified local crop. The [walkthrough](data_loader_walkthrough.md) gives the complete offline study command.

**Model comparison.** The study returns `model=not_run`. Agreement, SSS-only and GFW-only counts remain unevaluated. To compute them, use predictions from a frozen model on the same acquisition, units validated for that model, and exactly the common area with valid pixels. Compare geographic positions one-to-one with a distance tolerance selected on separate data. Preserve ambiguous associations and review disagreements alongside independent image samples.

## North Sea · 28 September 2020

The Danish archive contains the daily CSV for our xView3 scene `fc2f57371370c521v`. We retrieved its 548,648,391 compressed payload bytes from the monthly ZIP using byte ranges. We checked the member name, CRC32 and the 1,815,461,418 uncompressed bytes. Its CSV SHA-256 is `b92329935d89f783783e8f7370437851bdb741e85525349a71b4601419cb6296`. The original CSV content is available locally in `data/raw/danish_ais/2020-09-28/aisdk-2020-09-28.csv.gz`. [Danish Maritime Authority archive](https://www.dma.dk/safety-at-sea/navigational-information/ais-data) · [Publisher’s column definitions](https://s3.eu-central-1.amazonaws.com/aisdata.ais.dk/%21_README_information_CSV_files.txt)

We filtered 10,218,065 daily rows to Class A/B AIS messages with nine-digit MMSIs in 4–8°E, 55–57°N. The time window starts at 16:48:00 and ends just before 17:48:31. The overpass ran from 17:18:00 to 17:18:31 UTC. Repeated reports from a vessel remain separate. MMSI counts below are counts of distinct reported identifiers.

| Selection | Report rows | Distinct MMSIs |
| --- | ---: | ---: |
| Requested box and time window | 24,005 | 84 |
| On valid pixels in both xView3 radar bands | 23,111 | 77 |
| On valid pixels during the 31-second acquisition | 195 | 59 |

Of the 77 identifiers on valid pixels, 68 produced a report on or before the acquisition start and another on or after its end within the selected window. Twenty-eight had at least one fishing ship-type label. The extract and its receipt are under `data/processed/danish_ais/S1A_IW_GRDH_1SDV_20200928T171800_20200928T171831_034562_0405EA_F164/`. The `valid_vv` and `valid_vh` fields describe the raster pixels at each observed position. These figures establish usable observations for a methods pilot. They do not measure receiver completeness or successful radar-to-vessel matches. [Danish source terms](https://www.dma.dk/safety-at-sea/navigational-information/ais-data/ais-data-management-policy)

**Clock check.** The publisher defines a base-station timestamp and the CSV omits a timezone. We retained the original clock and labelled the UTC interpretation in a separate field. Of 115 archived UTC-stamped LSEG fixes for identifiers with an unambiguous exported mapping in the box on that date, 114 had agreement within 10 seconds and approximately 100 metres using UTC. Two met the same test using Danish summer time. Shared upstream messages are possible. This check supports UTC for this scene and does not establish independent coverage across providers.

## Free academic sample request

Sent to HiFleet on 25 November 2026. On 1 December the project team reported that HiFleet had declined to supply additional data. The request is closed. The number of AIS reports received in the Hainan viewport remains unknown.

**Recipient** · `support@hifleet.com`

**Subject** · Academic request for a small historical AIS extract near Hainan, 18 March 2019

[HiFleet contact](https://www.hifleet.com/about/index.html)

Hello HiFleet team,

We are a university project comparing vessel detections in historical Sentinel-1 radar imagery with received position reports. We found your March 2019 South China Sea dataset. Would you be willing to provide a small, free academic sample around one overpass on 18 March 2019?

Our study viewport is 110.42–110.48°E, 18.42–18.48°N. For reports immediately before and after a vessel crosses the viewport, an extract from 110.27–110.63°E, 18.27–18.63°N, between 10:18 and 11:19 **UTC** would help. We are interested in all vessel identifiers received in that area and interval, including fishing vessels where available. A stable pseudonymous identifier is sufficient. We need the original report time, its timezone, longitude and latitude. Speed, course, vessel type and receiver or message source would help if available.

Could you clarify whether the positions are observed or estimated, whether you downsample the data, and what is known about reception for that place and time? Please also let us know what the project team may retain and whether an academic demonstration may show individual positions or only aggregated results.

Thank you for considering the request.
