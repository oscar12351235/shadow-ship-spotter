import type {
  AisChoice,
  AisDensity,
  AisResponse,
  AisSource,
  Coverage,
  BBox,
  DetectionResult,
  GfwDetectionProps,
  GfwSensor,
  Job,
  PresenceProps,
  ScenesResponse,
} from "./types";

/** Error carrying the backend's message, safe to show to the user. */
export class ApiError extends Error {}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError("The backend is not reachable. Start it with `run.py --online serve`.");
  }
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* keep the status text */
    }
    throw new ApiError(detail);
  }
  return response.json() as Promise<T>;
}

const box = (b: BBox) => b.map((v) => v.toFixed(5)).join(",");

export const api = {
  scenes: (date: string, bbox: BBox, end?: string) =>
    call<ScenesResponse>(
      `/api/scenes?date=${date}&bbox=${box(bbox)}${end ? `&end=${end}` : ""}`,
    ),
  ais: (scene: string, bbox: BBox) =>
    call<AisResponse>(`/api/ais?scene=${encodeURIComponent(scene)}&bbox=${box(bbox)}`),
  sources: (scene: string, bbox: BBox) =>
    call<{ scene: string; sources: AisSource[] }>(
      `/api/ais/sources?scene=${encodeURIComponent(scene)}&bbox=${box(bbox)}`,
    ),
  gfwDetections: (kind: GfwSensor, bbox: BBox, start: string, end: string) =>
    call<GeoJSON.FeatureCollection<GeoJSON.Point, GfwDetectionProps>>(
      `/api/context/gfw-detections?kind=${kind}&bbox=${box(bbox)}&start=${start}&end=${end}`,
    ),
  submit: (scene: string, bbox: BBox, ais: AisChoice) =>
    call<Job>("/api/detections", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scene, bbox, ais, chips: true }),
    }),
  job: (id: string) => call<Job>(`/api/jobs/${id}`),
  coverage: (bbox: BBox, date: string, days = 7) =>
    call<Coverage>(`/api/coverage?bbox=${box(bbox)}&date=${date}&days=${days}`),
  aisDensity: (bbox: BBox, date: string) =>
    call<AisDensity>(`/api/context/ais-density?bbox=${box(bbox)}&date=${date}`),
  exportUrl: (key: string) => `/api/detections/${key}/export.zip`,
  result: (url: string) => call<DetectionResult>(url),
  presence: (bbox: BBox, start: string, end: string) =>
    call<GeoJSON.FeatureCollection<GeoJSON.Point, PresenceProps>>(
      `/api/context/gfw-presence?bbox=${box(bbox)}&start=${start}&end=${end}`,
    ),
};

/** Poll a job until it finishes, reporting each change; resolves with the final job. */
export async function waitForJob(
  job: Job,
  onUpdate: (job: Job) => void,
  intervalMs = 1000,
  signal?: AbortSignal,
): Promise<Job> {
  let current = job;
  onUpdate(current);
  while (current.state === "queued" || current.state === "running") {
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
    if (signal?.aborted) throw new ApiError("cancelled");
    current = await api.job(current.id);
    onUpdate(current);
  }
  return current;
}
