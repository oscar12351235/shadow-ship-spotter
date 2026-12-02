/** Shapes returned by the backend (`docs/backend.md`, `docs/inference.md`). */

export type BBox = [number, number, number, number]; // west, south, east, north

export interface Scene {
  scene: string;
  source: string;
  detectable: boolean;
  start_utc: string;
  end_utc: string;
  covers_bbox: boolean;
  bbox_fraction: number | null;
  footprint: GeoJSON.Polygon | GeoJSON.MultiPolygon | null;
}

export interface ScenesResponse {
  state: string;
  date: string;
  end: string;
  bbox: BBox;
  scenes: Scene[];
  message: string | null;
}

export interface AisPosition {
  mmsi: number;
  t: number; // UTC epoch seconds
  lon: number;
  lat: number;
  sog_kn?: number | null;
  cog_deg?: number | null;
  name?: string | null;
  ship_type?: string | null;
  transponder?: string | null;
}

export interface AisResponse {
  available: boolean;
  fetch_on_reveal?: boolean;
  source: string;
  reports?: number;
  positions: AisPosition[];
  message?: string;
}

export type AisSourceId = "danish" | "gfw-presence";
export type AisChoice = AisSourceId | "none";

export interface AisSource {
  id: AisSourceId;
  label: string;
  level: "position" | "cell";
  ready: boolean;
  detail: string;
}

export type JobState = "queued" | "running" | "done" | "failed";

export interface Job {
  id: string;
  key: string;
  state: JobState;
  stage: string | null;
  created_utc: string;
  finished_utc: string | null;
  result_url: string | null;
  cached: boolean;
  error: string | null;
}

export type Status = "matched" | "unmatched" | "fixed_structure" | "insufficient";
export type Queue = "budget" | "high_recall";

export interface DetectionProps {
  kind: "detection";
  id: string;
  queue: Queue;
  rank: number;
  score: number;
  radar_contrast: number;
  imaged_utc: string;
  status: Status;
  status_reason: string;
  ais_mmsi: number | null;
  ais_distance_m: number | null;
  match_level?: "position" | "cell" | "gfw-vessel" | null;
  shore_m?: number | null;
  gfw?: { detected: boolean; matched_to_ais: boolean; flag: string | null; cell_distance_m: number };
  persistence?: { passes_checked: number; seen_on: string[] };
  chip_png_base64?: string;
}

export interface Share {
  detections: number;
  matched: number;
  share: number | null;
  passes: number;
}

export interface Coverage {
  bbox: BBox;
  resolution_deg: number;
  width: number;
  height: number;
  start: string;
  end: string;
  days_in_range: number;
  days_with_imagery: number;
  max_days: number;
  counts: number[][];
  footprints: { id: string; start_utc: string; platform: string | null; orbit: string | null; geometry: GeoJSON.Geometry }[];
  items: number;
  truncated: boolean;
}

export interface AisDensity {
  date: string;
  resolution_deg: number;
  cells: [number, number, number][]; // lon, lat (cell centre), vessel-hours
  note: string | null;
}

export interface AisVesselProps {
  kind: "ais_vessel";
  mmsi: number;
  name: string | null;
  ship_type: string | null;
  sog_kn: number | null;
  cog_deg: number | null;
  position: string;
  report_gap_s: number;
  detected: boolean;
}

export interface GfwPredictionProps {
  kind: "gfw_prediction";
  gfw_category: string;
  gfw_length_m: number | null;
  our_detection_within_200m: boolean;
}

export type FeatureProps = DetectionProps | AisVesselProps | GfwPredictionProps;

export interface ResultMetadata {
  schema: string;
  scene: string;
  acquisition_utc: [string, string];
  aoi: BBox;
  aoi_coverage_fraction: number;
  footprint: GeoJSON.Polygon | GeoJSON.MultiPolygon;
  generated_utc: string;
  caution: string;
  state: "complete" | "partial_coverage" | "no_imagery";
  model?: { name: string; file: string; sha256: string };
  ais?: {
    source: string;
    level?: "cell";
    vessels_positioned?: number;
    gate_m?: number;
    cells_in_area?: number;
    cells_with_margin?: number;
    match_radius_m?: number;
  } | null;
  gfw_reference?: {
    source: string;
    predictions: number;
    with_our_detection_within_200m: number;
  } | null;
  counts?: Record<string, number>;
  radar_overlay?: RadarOverlay | null;
  persistence?: {
    radius_m: number;
    references: { scene: string; date: string; detections: number }[];
    checked: number;
    persistent: number;
    newly_fixed: number;
  };
  gfw_same_pass?: {
    available: boolean;
    cells?: number;
    vessels?: number;
    matched_by_gfw?: number;
    cells_with_our_detection?: number;
    our_detections_corroborated?: number;
    note?: string;
  };
  ais_expectation?: { window: [string, string]; time_of_day_utc: string; all_passes: Share; same_time_of_day: Share };
  evidence_errors?: Record<string, string>;
  evidence?: { skipped: string };
}

export interface RadarOverlay {
  url: string;
  bounds: [[number, number], [number, number]]; // [[south, west], [north, east]]
  pixel_m: number;
  band: string;
  db_range: [number, number];
}

export type View = "map" | "radar" | "both";

export interface DetectionResult {
  type: "FeatureCollection";
  features: GeoJSON.Feature<GeoJSON.Point, FeatureProps>[];
  metadata: ResultMetadata;
}

export type GfwSensor = "sar" | "sentinel2";

export interface GfwDetectionProps {
  kind: "gfw_detection";
  sensor: string;
  date: string;
  detections: number;
  matched_to_ais: boolean;
  flag: string | null;
}

export interface PresenceProps {
  kind: "gfw_presence";
  hour_utc: string;
  flag: string;
  vessel_hours: number;
  vessels: number;
}
