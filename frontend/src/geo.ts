import type { AisPosition, BBox, DetectionProps, Queue, Scene, Status } from "./types";

/** Largest side of a box the backend accepts in one radar window, with margin for swath tilt. */
export const MAX_SIDE_KM = 60;

export function bboxSizeKm([w, s, e, n]: BBox): { widthKm: number; heightKm: number } {
  const midLat = ((s + n) / 2) * (Math.PI / 180);
  return { widthKm: (e - w) * 111.32 * Math.cos(midLat), heightKm: (n - s) * 110.57 };
}

export function areaProblem(b: BBox): string | null {
  const [w, s, e, n] = b;
  if (!(w < e && s < n) || w < -180 || e > 180 || s < -90 || n > 90) return "Choose a valid area.";
  const { widthKm, heightKm } = bboxSizeKm(b);
  if (Math.max(widthKm, heightKm) > MAX_SIDE_KM)
    return `The area is ${Math.round(widthKm)} × ${Math.round(heightKm)} km. Zoom in or draw a zone of at most ${MAX_SIDE_KM} km per side.`;
  return null;
}

/** Each vessel's report closest in time to the overpass, within the given window. */
export function positionsAt(positions: AisPosition[], t: number, windowS = 30 * 60): AisPosition[] {
  const best = new Map<number, AisPosition>();
  for (const p of positions) {
    if (Math.abs(p.t - t) > windowS) continue;
    const prev = best.get(p.mmsi);
    if (!prev || Math.abs(p.t - t) < Math.abs(prev.t - t)) best.set(p.mmsi, p);
  }
  return [...best.values()];
}

export const STATUSES: Status[] = ["matched", "unmatched", "fixed_structure", "insufficient"];

export const STATUS_LABEL: Record<Status, string> = {
  matched: "Matched to AIS",
  unmatched: "Unmatched (AIS reception shown nearby)",
  fixed_structure: "Fixed structure (seen on other passes, or mapped)",
  insufficient: "Insufficient AIS information",
};

/** Fixed categorical order (validated palette slots); grey for the "not decidable" state. */
export const STATUS_COLOR: Record<Status, string> = {
  matched: "#2a78d6",
  unmatched: "#eb6834",
  fixed_structure: "#1baf7a",
  insufficient: "#8d8c86",
};

export function inQueue(d: DetectionProps, queue: Queue): boolean {
  return queue === "high_recall" || d.queue === "budget";
}

export function countByStatus(detections: DetectionProps[], queue: Queue): Record<Status, number> {
  const counts: Record<Status, number> = { matched: 0, unmatched: 0, fixed_structure: 0, insufficient: 0 };
  for (const d of detections) if (inQueue(d, queue)) counts[d.status] += 1;
  return counts;
}

/** UTC days (YYYY-MM-DD) that have at least one detectable acquisition. */
export function availableDays(scenes: Scene[]): string[] {
  return [...new Set(scenes.filter((s) => s.detectable).map((s) => s.start_utc.slice(0, 10)))].sort();
}

export function shiftDay(day: string, days: number): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

export function midTime(scene: Scene): number {
  return (Date.parse(scene.start_utc) + Date.parse(scene.end_utc)) / 2000;
}
