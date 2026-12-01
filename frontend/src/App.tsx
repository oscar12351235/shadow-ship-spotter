import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, waitForJob } from "./api";
import {
  areaProblem,
  availableDays,
  bboxSizeKm,
  countByStatus,
  midTime,
  positionsAt,
  shiftDay,
  STATUS_COLOR,
  STATUS_LABEL,
  STATUSES,
} from "./geo";
import { MapView, type MapLayers } from "./MapView";
import type {
  AisResponse,
  AisVesselProps,
  BBox,
  DetectionProps,
  DetectionResult,
  GfwPredictionProps,
  Job,
  PresenceProps,
  Queue,
  ScenesResponse,
  View,
} from "./types";

type Load<T> = { state: "idle" } | { state: "loading" } | { state: "error"; error: string } | { state: "done"; value: T };

const DEMOS = [
  {
    label: "North Sea, 28 Sep 2020 (with Danish AIS)",
    bbox: [7.95, 55.3, 8.45, 55.6] as BBox,
    date: "2020-09-28",
  },
  { label: "Hainan, 18 Mar 2019 (no AIS source)", bbox: [110.2, 18.2, 110.7, 18.6] as BBox, date: "2019-03-18" },
];

function readUrl() {
  const q = new URLSearchParams(window.location.search);
  const parts = q.get("bbox")?.split(",").map(Number);
  const bbox = parts && parts.length === 4 && parts.every(Number.isFinite) ? (parts as BBox) : null;
  return {
    bbox,
    date: q.get("date"),
    scene: q.get("scene"),
    reveal: q.get("reveal") === "1",
    detection: q.get("detection"),
  };
}

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
const fmtTime = (iso: string) => iso.replace("T", " ").replace(/\.\d+|\+00:00|Z/g, "") + " UTC";

export default function App() {
  const url = useMemo(readUrl, []);
  const initialView = useMemo(() => {
    if (url.bbox) {
      const [w, s, e, n] = url.bbox;
      return { center: [(s + n) / 2, (w + e) / 2] as [number, number], zoom: 10 };
    }
    return { center: [15, 113] as [number, number], zoom: 5 };
  }, [url]);

  const [viewport, setViewport] = useState<BBox | null>(null);
  const [zone, setZone] = useState<BBox | null>(url.bbox);
  const [drawing, setDrawing] = useState(false);
  const [fitTo, setFitTo] = useState<{ box: BBox; seq: number } | null>(url.bbox ? { box: url.bbox, seq: 1 } : null);
  const [date, setDate] = useState(url.date ?? new Date(Date.now() - 86_400_000).toISOString().slice(0, 10));
  const [search, setSearch] = useState<Load<{ day: ScenesResponse; range: ScenesResponse; area: BBox }>>({
    state: "idle",
  });
  const [sceneId, setSceneId] = useState<string | null>(null);
  const [ais, setAis] = useState<Load<AisResponse>>({ state: "idle" });
  const [presence, setPresence] = useState<Load<GeoJSON.Feature<GeoJSON.Point, PresenceProps>[]>>({ state: "idle" });
  const [job, setJob] = useState<Job | null>(null);
  const [revealError, setRevealError] = useState<string | null>(null);
  const [result, setResult] = useState<DetectionResult | null>(null);
  const [queue, setQueue] = useState<Queue>("budget");
  const [view, setView] = useState<View>("radar");
  const [show, setShow] = useState({ ais: true, detections: true, gfw: true, presence: false });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const auto = useRef({ scene: url.scene, reveal: url.reveal, started: false });

  const area = zone ?? viewport;
  const problem = area ? areaProblem(area) : "Move the map or draw a zone.";
  const searched = search.state === "done" ? search.value : null;
  const stale = !!(searched && area && JSON.stringify(searched.area) !== JSON.stringify(area));
  const scene = searched?.day.scenes.find((s) => s.scene === sceneId) ?? null;

  const resetResults = () => {
    setJob(null);
    setResult(null);
    setRevealError(null);
    setSelectedId(null);
  };

  const runSearch = useCallback(
    async (searchArea: BBox, day: string) => {
      resetResults();
      setSceneId(null);
      setAis({ state: "idle" });
      setPresence({ state: "idle" });
      setSearch({ state: "loading" });
      try {
        const [dayResp, range] = await Promise.all([
          api.scenes(day, searchArea),
          api.scenes(shiftDay(day, -7), searchArea, shiftDay(day, 7)),
        ]);
        setSearch({ state: "done", value: { day: dayResp, range, area: searchArea } });
        const wanted = dayResp.scenes.find((s) => s.scene === auto.current.scene && s.detectable);
        const first = wanted ?? dayResp.scenes.find((s) => s.detectable);
        setSceneId(first?.scene ?? null);
      } catch (e) {
        setSearch({ state: "error", error: message(e) });
      }
    },
    [],
  );

  // Deep links (?bbox=&date=&scene=&reveal=1) and demo buttons start a search directly.
  useEffect(() => {
    if (url.bbox && url.date && !auto.current.started) {
      auto.current.started = true;
      void runSearch(url.bbox, url.date);
    }
  }, [url, runSearch]);

  // Load the AIS layer for the chosen acquisition.
  useEffect(() => {
    if (!scene || !searched) return;
    let live = true;
    setAis({ state: "loading" });
    api
      .ais(scene.scene, searched.area)
      .then((r) => live && setAis({ state: "done", value: r }))
      .catch((e) => live && setAis({ state: "error", error: message(e) }));
    return () => {
      live = false;
    };
  }, [scene, searched]);

  // GFW presence for the acquisition day, only when the layer is switched on.
  useEffect(() => {
    if (!show.presence || !scene || !searched || presence.state !== "idle") return;
    const day = scene.start_utc.slice(0, 10);
    setPresence({ state: "loading" });
    api
      .presence(searched.area, day, shiftDay(day, 1))
      .then((fc) => {
        const hour = scene.start_utc.slice(0, 13).replace("T", " ");
        // Keep the overpass hour and the hours either side.
        const near = fc.features.filter((f) => Math.abs(Date.parse(`${f.properties.hour_utc}:00Z`) - Date.parse(`${hour}:00Z`)) <= 3_600_000);
        setPresence({ state: "done", value: near });
      })
      .catch((e) => setPresence({ state: "error", error: message(e) }));
  }, [show.presence, scene, searched, presence.state]);

  const aisAvailable = ais.state === "done" && ais.value.available;

  const reveal = useCallback(async () => {
    if (!scene || !searched) return;
    resetResults();
    try {
      const submitted = await api.submit(scene.scene, searched.area, aisAvailable ? "danish" : "none");
      const final = await waitForJob(submitted, setJob);
      if (final.state === "failed" || !final.result_url) {
        setRevealError(final.error ?? "The detection job failed.");
        return;
      }
      const loaded = await api.result(final.result_url);
      setResult(loaded);
      if (url.detection) setSelectedId(url.detection);
    } catch (e) {
      setRevealError(e instanceof ApiError ? e.message : message(e));
    }
  }, [scene, searched, aisAvailable, url.detection]);

  // Deep link with reveal=1: reveal once the acquisition and its AIS state are known.
  useEffect(() => {
    if (auto.current.reveal && scene && (ais.state === "done" || ais.state === "error")) {
      auto.current.reveal = false;
      void reveal();
    }
  }, [scene, ais.state, reveal]);

  const detections = useMemo(
    () =>
      (result?.features.filter((f) => f.properties.kind === "detection") ?? []) as GeoJSON.Feature<
        GeoJSON.Point,
        DetectionProps
      >[],
    [result],
  );
  const aisAfter = useMemo(
    () =>
      (result?.features.filter((f) => f.properties.kind === "ais_vessel") ?? []) as GeoJSON.Feature<
        GeoJSON.Point,
        AisVesselProps
      >[],
    [result],
  );
  const gfw = useMemo(
    () =>
      (result?.features.filter((f) => f.properties.kind === "gfw_prediction") ?? []) as GeoJSON.Feature<
        GeoJSON.Point,
        GfwPredictionProps
      >[],
    [result],
  );
  const aisBefore = useMemo(() => {
    if (ais.state !== "done" || !scene || !searched) return [];
    const [w, s_, e, n] = searched.area;
    return positionsAt(ais.value.positions, midTime(scene)).filter(
      (p) => p.lon >= w && p.lon <= e && p.lat >= s_ && p.lat <= n,
    );
  }, [ais, scene, searched]);
  const counts = useMemo(() => countByStatus(detections.map((d) => d.properties), queue), [detections, queue]);
  const selected = detections.find((d) => d.properties.id === selectedId) ?? null;
  const detailRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (selected) detailRef.current?.scrollIntoView({ block: "nearest" });
  }, [selected]);

  const layers: MapLayers = useMemo(
    () => ({
      zone,
      footprints: [
        ...(searched?.day.scenes ?? [])
          .filter((s) => s.footprint)
          .map((s) => ({ id: s.scene, geometry: s.footprint as GeoJSON.Geometry, selected: s.scene === sceneId })),
      ],
      aisBefore,
      aisAfter,
      detections,
      gfw,
      presence: presence.state === "done" ? presence.value : [],
      queue,
      show,
      selectedId,
    }),
    [zone, searched, sceneId, aisBefore, aisAfter, detections, gfw, presence, queue, show, selectedId],
  );

  const startDemo = (d: (typeof DEMOS)[number]) => {
    setZone(d.bbox);
    setDate(d.date);
    setFitTo({ box: d.bbox, seq: Date.now() });
    void runSearch(d.bbox, d.date);
  };

  const days = searched ? availableDays(searched.range.scenes) : [];
  const working = job && (job.state === "queued" || job.state === "running");
  const size = area ? bboxSizeKm(area) : null;

  return (
    <div className="app">
      <MapView
        layers={layers}
        drawing={drawing}
        initialView={initialView}
        fitTo={fitTo}
        radar={result?.metadata.radar_overlay ?? null}
        view={view}
        onViewport={setViewport}
        onZoneDrawn={(b) => {
          setZone(b);
          setDrawing(false);
        }}
        onSelect={setSelectedId}
      />
      <aside className="side">
        <header>
          <h1>Shadow Ship Spotter</h1>
          <p className="muted">Radar detections compared with AIS, for one Sentinel-1 overpass at a time.</p>
        </header>

        <section>
          <h2>1. Area</h2>
          <div className="row">
            <button onClick={() => setDrawing((v) => !v)} aria-pressed={drawing}>
              {drawing ? "Drag on the map…" : "Draw a zone"}
            </button>
            <button onClick={() => setZone(null)} disabled={!zone}>
              Use map view
            </button>
          </div>
          <p className="muted">
            {zone ? "Drawn zone" : "Visible map area"}
            {size ? ` · ${Math.round(size.widthKm)} × ${Math.round(size.heightKm)} km` : ""}
          </p>
          {problem && <p className="warn">{problem}</p>}
          <details>
            <summary>Examples</summary>
            {DEMOS.map((d) => (
              <button key={d.label} className="link" onClick={() => startDemo(d)}>
                {d.label}
              </button>
            ))}
          </details>
        </section>

        <section>
          <h2>2. Date and acquisition</h2>
          <div className="row">
            <input type="date" value={date} onChange={(e) => setDate(e.target.value)} aria-label="Date (UTC)" />
            <button onClick={() => area && runSearch(area, date)} disabled={!!problem || search.state === "loading"}>
              {search.state === "loading" ? "Searching…" : "Find imagery"}
            </button>
          </div>
          {search.state === "error" && <p className="error">Imagery search failed: {search.error}</p>}
          {stale && <p className="warn">The area changed. Search again to use it.</p>}
          {searched && (
            <>
              <div className="days" aria-label="Days with imagery, a week either side">
                {Array.from({ length: 15 }, (_, i) => shiftDay(searched.day.date, i - 7)).map((d) => (
                  <button
                    key={d}
                    className={`day ${days.includes(d) ? "has" : ""} ${d === searched.day.date ? "on" : ""}`}
                    title={`${d}${days.includes(d) ? ": imagery available" : ": no imagery"}`}
                    onClick={() => {
                      setDate(d);
                      void runSearch(searched.area, d);
                    }}
                  >
                    {d.slice(8)}
                  </button>
                ))}
              </div>
              {searched.day.scenes.length === 0 ? (
                <p className="empty">No imagery available for this date and area. Days with imagery are marked above.</p>
              ) : (
                <ul className="scenes">
                  {searched.day.scenes.map((s) => (
                    <li key={s.scene}>
                      <label>
                        <input
                          type="radio"
                          name="scene"
                          checked={s.scene === sceneId}
                          disabled={!s.detectable}
                          onChange={() => {
                            setSceneId(s.scene);
                            resetResults();
                            setPresence({ state: "idle" });
                          }}
                        />
                        {fmtTime(s.start_utc)} · {s.scene.slice(0, 3)}
                        {s.bbox_fraction != null && ` · covers ${Math.round(s.bbox_fraction * 100)}%`}
                        {!s.detectable && " · local xView3 copy (not used for detection)"}
                      </label>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </section>

        {scene && (
          <section>
            <h2>3. AIS at the overpass</h2>
            {ais.state === "loading" && <p className="muted">Loading AIS…</p>}
            {ais.state === "error" && <p className="error">AIS could not be loaded: {ais.error}</p>}
            {ais.state === "done" &&
              (ais.value.available ? (
                <p>
                  <strong>{aisBefore.length}</strong> AIS vessels in the area reported within ±30 min (Danish Maritime
                  Authority).
                </p>
              ) : (
                <p className="empty">No AIS source for this area and time: every detection will be "insufficient AIS information".</p>
              ))}
            <label className="toggle">
              <input type="checkbox" checked={show.presence} onChange={(e) => setShow({ ...show, presence: e.target.checked })} />
              GFW AIS presence near the overpass hour (context)
            </label>
            {show.presence && presence.state === "loading" && <p className="muted">Loading GFW presence…</p>}
            {show.presence && presence.state === "error" && <p className="error">{presence.error}</p>}
            {show.presence && presence.state === "done" && (
              <p className="muted">{presence.value.length} hourly 0.01° cells with AIS presence (GFW).</p>
            )}
            <button className="reveal" onClick={reveal} disabled={!!working || !!problem || stale}>
              {working ? "Revealing…" : "Reveal hidden vessels"}
            </button>
            {working && (
              <p className="progress" role="status">
                <span className="spinner" aria-hidden /> {job?.stage ?? job?.state}…
              </p>
            )}
            {revealError && <p className="error">{revealError}</p>}
          </section>
        )}

        {result && (
          <section>
            <h2>4. Result</h2>
            {result.metadata.radar_overlay && (
              <div className="segmented" role="radiogroup" aria-label="Background">
                {(
                  [
                    ["map", "Map"],
                    ["radar", "Radar"],
                    ["both", "Radar on map"],
                  ] as [View, string][]
                ).map(([v, label]) => (
                  <button key={v} role="radio" aria-checked={view === v} onClick={() => setView(v)}>
                    {label}
                  </button>
                ))}
              </div>
            )}
            {result.metadata.radar_overlay && view !== "map" && (
              <p className="muted small">
                Sentinel-1 {result.metadata.radar_overlay.band} backscatter, {result.metadata.radar_overlay.db_range[0]} to{" "}
                {result.metadata.radar_overlay.db_range[1]} dB, {result.metadata.radar_overlay.pixel_m} m pixels. Bright points are
                strong radar returns.
              </p>
            )}
            {result.metadata.state === "partial_coverage" && (
              <p className="warn">The acquisition covers {Math.round(result.metadata.aoi_coverage_fraction * 100)}% of the area.</p>
            )}
            <table className="counts">
              <tbody>
                <tr>
                  <td>AIS-visible vessels</td>
                  <td>{aisAfter.length || aisBefore.length}</td>
                </tr>
                <tr>
                  <td>Radar detections</td>
                  <td>{detections.filter((d) => queue === "high_recall" || d.properties.queue === "budget").length}</td>
                </tr>
                {STATUSES.map((s) => (
                  <tr key={s}>
                    <td>
                      <span className="key" style={{ background: STATUS_COLOR[s] }} />
                      {STATUS_LABEL[s]}
                    </td>
                    <td>{counts[s]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="row" role="radiogroup" aria-label="Queue">
              <label>
                <input type="radio" checked={queue === "budget"} onChange={() => setQueue("budget")} /> Budget queue
              </label>
              <label>
                <input type="radio" checked={queue === "high_recall"} onChange={() => setQueue("high_recall")} /> High-recall queue
              </label>
            </div>
            <div className="layers">
              <label className="toggle">
                <input type="checkbox" checked={show.detections} onChange={(e) => setShow({ ...show, detections: e.target.checked })} />
                Radar detections
              </label>
              <label className="toggle">
                <input type="checkbox" checked={show.ais} onChange={(e) => setShow({ ...show, ais: e.target.checked })} />
                <span className="glyph ais" aria-hidden /> AIS vessels
              </label>
              {gfw.length > 0 && (
                <label className="toggle">
                  <input type="checkbox" checked={show.gfw} onChange={(e) => setShow({ ...show, gfw: e.target.checked })} />
                  <span className="glyph gfw" aria-hidden /> GFW detections, matched to AIS by GFW ({gfw.length})
                </label>
              )}
            </div>
            <p className="note">{result.metadata.caution}</p>
            <p className="muted small">
              Model {result.metadata.model?.name} ({result.metadata.model?.sha256.slice(0, 10)}) · {job?.cached ? "loaded from an earlier run" : "computed now"} ·{" "}
              {fmtTime(result.metadata.generated_utc)}
            </p>
          </section>
        )}

        {selected && (
          <section className="detail" aria-live="polite" ref={detailRef}>
            <h2>Detection</h2>
            {selected.properties.chip_png_base64 && (
              <img src={`data:image/png;base64,${selected.properties.chip_png_base64}`} alt="Radar patch, VV, 480 m across" />
            )}
            <p>
              <span className="key" style={{ background: STATUS_COLOR[selected.properties.status] }} />
              <strong>{STATUS_LABEL[selected.properties.status]}</strong>
            </p>
            <p className="muted">{selected.properties.status_reason}</p>
            <dl>
              <dt>Position</dt>
              <dd>
                {selected.geometry.coordinates[1].toFixed(5)}, {selected.geometry.coordinates[0].toFixed(5)}
              </dd>
              <dt>Imaged</dt>
              <dd>{fmtTime(selected.properties.imaged_utc)}</dd>
              <dt>Model</dt>
              <dd>{result?.metadata.model?.name}</dd>
              <dt>Score</dt>
              <dd>
                {selected.properties.score} (rank {selected.properties.rank}, {selected.properties.queue === "budget" ? "budget and high-recall queues" : "high-recall queue"})
              </dd>
              <dt>Radar contrast</dt>
              <dd>{selected.properties.radar_contrast}</dd>
              {selected.properties.ais_mmsi && (
                <>
                  <dt>Matched AIS</dt>
                  <dd>
                    MMSI {selected.properties.ais_mmsi} at {selected.properties.ais_distance_m} m
                  </dd>
                </>
              )}
              <dt>Result</dt>
              <dd>{job?.cached ? "Loaded from an earlier run" : "Computed now"}</dd>
            </dl>
          </section>
        )}
      </aside>
    </div>
  );
}
