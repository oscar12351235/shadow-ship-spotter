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
import { MapView, type MapLayers, type PlanLayers } from "./MapView";
import type {
  AisChoice,
  AisDensity,
  AisResponse,
  AisSource,
  AisVesselProps,
  BBox,
  Coverage,
  DetectionProps,
  DetectionResult,
  ResultMetadata,
  GfwDetectionProps,
  GfwPredictionProps,
  Job,
  PresenceProps,
  Queue,
  ScenesResponse,
  View,
} from "./types";

type Load<T> = { state: "idle" } | { state: "loading" } | { state: "error"; error: string } | { state: "done"; value: T };
type GfwCells = GeoJSON.Feature<GeoJSON.Point, GfwDetectionProps>[];

const DEMOS = [
  {
    label: "North Sea, 28 Sep 2020 (with Danish AIS)",
    bbox: [7.95, 55.3, 8.45, 55.6] as BBox,
    date: "2020-09-28",
  },
  { label: "Hainan, 18 Mar 2019 (GFW AIS presence, cell level)", bbox: [110.2, 18.2, 110.7, 18.6] as BBox, date: "2019-03-18" },
  {
    label: "Pearl River estuary, 27 Nov 2026 (Sentinel-1D, GFW AIS cell level)",
    bbox: [113.85, 22.0, 114.25, 22.3] as BBox,
    date: "2026-11-27",
  },
  {
    label: "North Sea, 24 Nov 2026 (Sentinel-1D, Danish AIS read on demand)",
    bbox: [7.95, 55.3, 8.45, 55.6] as BBox,
    date: "2026-11-24",
  },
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
    ais: q.get("ais") as AisChoice | null,
    plan: new Set((q.get("plan") ?? "").split(",")),
  };
}

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
const pct = (v: number | null | undefined) => (v == null ? "n/a" : `${Math.round(100 * v)}%`);
const MAX_PLAN_DEG = 30;

const QUEUE_HELP =
  "Budget queue: the top of the ranking, cut for a fixed review workload. On 131 untouched test acquisitions it " +
  "found 59% of labelled vessels, with 4.6 alerts per 100 km² that matched no labelled vessel. High-recall queue: " +
  "a lower cut chosen to miss few vessels; it found 86% of labelled vessels, with 26 such alerts per 100 km². " +
  "The budget queue is part of the high-recall queue.";

/** Plain-text details of one detection, to paste into a message or a conversation. */
function detectionText(f: GeoJSON.Feature<GeoJSON.Point, DetectionProps>, meta: ResultMetadata, key: string | undefined) {
  const p = f.properties;
  const [lon, lat] = f.geometry.coordinates;
  const lines = [
    `Detection ${p.id}`,
    `Observation ${key ?? "?"} · ${meta.scene} · imaged ${p.imaged_utc}`,
    `Position ${lat.toFixed(5)}, ${lon.toFixed(5)}`,
    `Queue ${p.queue === "budget" ? "budget (and high-recall)" : "high-recall only"} · rank ${p.rank} · score ${p.score} · radar contrast ${p.radar_contrast}`,
    `Status ${STATUS_LABEL[p.status]}: ${p.status_reason}`,
    `AIS match level ${p.match_level ?? "none"}${p.ais_mmsi ? ` · MMSI ${p.ais_mmsi} at ${p.ais_distance_m} m` : ""}`,
    `Distance to shore ${p.shore_m == null ? "over 500 m" : `${p.shore_m} m`}`,
    `GFW radar model on this pass: ${p.gfw?.detected ? (p.gfw.matched_to_ais ? `detected, matched to AIS${p.gfw.flag ? ` (${p.gfw.flag})` : ""}` : "detected, not matched to AIS") : "no GFW detection here"}`,
    `Other passes: ${p.persistence ? (p.persistence.seen_on.length ? `seen on ${p.persistence.seen_on.join(", ")}` : `not seen on ${p.persistence.passes_checked} pass(es) checked`) : "not checked"}`,
  ];
  return lines.join("\n");
}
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
  const [sources, setSources] = useState<Load<AisSource[]>>({ state: "idle" });
  const [aisChoice, setAisChoice] = useState<AisChoice>("none");
  const [ais, setAis] = useState<Load<AisResponse>>({ state: "idle" });
  const [satellite, setSatellite] = useState<Load<{ s2: GfwCells; s1: GfwCells }>>({ state: "idle" });
  const [presence, setPresence] = useState<Load<GeoJSON.Feature<GeoJSON.Point, PresenceProps>[]>>({ state: "idle" });
  const [job, setJob] = useState<Job | null>(null);
  const [revealError, setRevealError] = useState<string | null>(null);
  const [result, setResult] = useState<DetectionResult | null>(null);
  const [queue, setQueue] = useState<Queue>("budget");
  const [view, setView] = useState<View>("radar");
  const [show, setShow] = useState({ ais: true, detections: true, gfw: true, presence: false, s2: true, s1: false });
  const [planShow, setPlanShow] = useState({
    days: url.plan.has("days"),
    footprints: url.plan.has("footprints"),
    density: url.plan.has("density"),
  });
  const [coverage, setCoverage] = useState<Load<Coverage>>({ state: "idle" });
  const [density, setDensity] = useState<Load<AisDensity>>({ state: "idle" });
  const [copied, setCopied] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const auto = useRef({ scene: url.scene, reveal: url.reveal, ais: url.ais, started: false });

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
      setSources({ state: "idle" });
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

  // AIS sources that apply to the chosen acquisition; the best one is preselected.
  useEffect(() => {
    if (!scene || !searched) return;
    let live = true;
    setSources({ state: "loading" });
    api
      .sources(scene.scene, searched.area)
      .then((r) => {
        if (!live) return;
        setSources({ state: "done", value: r.sources });
        const wanted = r.sources.find((s) => s.id === auto.current.ais);
        setAisChoice(auto.current.ais === "none" ? "none" : ((wanted ?? r.sources[0])?.id ?? "none"));
      })
      .catch((e) => {
        if (!live) return;
        setSources({ state: "error", error: message(e) });
        setAisChoice("none");
      });
    return () => {
      live = false;
    };
  }, [scene, searched]);

  // GFW's own Sentinel-2 and Sentinel-1 detections over the fortnight shown in the day strip.
  useEffect(() => {
    if (!searched) return;
    let live = true;
    const from = shiftDay(searched.day.date, -7);
    const to = shiftDay(searched.day.date, 8);
    setSatellite({ state: "loading" });
    Promise.all([
      api.gfwDetections("sentinel2", searched.area, from, to),
      api.gfwDetections("sar", searched.area, from, to),
    ])
      .then(([s2, s1]) => live && setSatellite({ state: "done", value: { s2: s2.features, s1: s1.features } }))
      .catch((e) => live && setSatellite({ state: "error", error: message(e) }));
    return () => {
      live = false;
    };
  }, [searched]);

  // Planning layers follow the map view and the date, debounced while the map moves.
  const planView = viewport ? viewport.map((v) => Math.round(v * 20) / 20).join(",") : null;
  useEffect(() => {
    if (!(planShow.days || planShow.footprints) || !viewport) return;
    const [w, s, e, n] = viewport;
    if (e - w > MAX_PLAN_DEG || n - s > MAX_PLAN_DEG) {
      setCoverage({ state: "error", error: "Zoom in to see coverage (views up to 30° across)." });
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      setCoverage({ state: "loading" });
      api
        .coverage(viewport, date)
        .then((c) => live && setCoverage({ state: "done", value: c }))
        .catch((err) => live && setCoverage({ state: "error", error: message(err) }));
    }, 500);
    return () => {
      live = false;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [planShow.days, planShow.footprints, planView, date]);
  useEffect(() => {
    if (!planShow.density || !viewport) return;
    const [w, s, e, n] = viewport;
    if (e - w > MAX_PLAN_DEG || n - s > MAX_PLAN_DEG) {
      setDensity({ state: "error", error: "Zoom in to see AIS density (views up to 30° across)." });
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      setDensity({ state: "loading" });
      api
        .aisDensity(viewport, date)
        .then((d) => live && setDensity({ state: "done", value: d }))
        .catch((err) => live && setDensity({ state: "error", error: message(err) }));
    }, 500);
    return () => {
      live = false;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [planShow.density, planView, date]);
  const plan: PlanLayers = useMemo(
    () => ({
      coverage: coverage.state === "done" && (planShow.days || planShow.footprints) ? coverage.value : null,
      days: planShow.days,
      footprints: planShow.footprints,
      density: density.state === "done" && planShow.density ? density.value : null,
    }),
    [coverage, density, planShow],
  );

  // Cell-level AIS is the GFW presence layer: show it whenever that source is chosen.
  useEffect(() => {
    if (aisChoice === "gfw-presence") setShow((v) => ({ ...v, presence: true }));
  }, [aisChoice]);

  // Danish AIS positions for the chosen acquisition, when that source is chosen.
  useEffect(() => {
    if (!scene || !searched || aisChoice !== "danish") {
      setAis({ state: "idle" });
      return;
    }
    let live = true;
    setAis({ state: "loading" });
    api
      .ais(scene.scene, searched.area)
      .then((r) => live && setAis({ state: "done", value: r }))
      .catch((e) => live && setAis({ state: "error", error: message(e) }));
    return () => {
      live = false;
    };
  }, [scene, searched, aisChoice]);

  // GFW presence for the acquisition day, only when the layer is switched on.
  useEffect(() => {
    if (!show.presence || !scene || !searched || presence.state !== "idle") return;
    const day = scene.start_utc.slice(0, 10);
    setPresence({ state: "loading" });
    api
      .presence(searched.area, day, shiftDay(day, 1))
      .then((fc) => {
        // Keep the overpass hour, the hour the cell-level comparison uses.
        const hour = `${scene.start_utc.slice(0, 13).replace("T", " ")}:00`;
        setPresence({ state: "done", value: fc.features.filter((f) => f.properties.hour_utc === hour) });
      })
      .catch((e) => setPresence({ state: "error", error: message(e) }));
  }, [show.presence, scene, searched, presence.state]);

  const reveal = useCallback(async () => {
    if (!scene || !searched) return;
    resetResults();
    try {
      const submitted = await api.submit(scene.scene, searched.area, aisChoice);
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
  }, [scene, searched, aisChoice, url.detection]);

  // Deep link with reveal=1: reveal once the acquisition's AIS sources are known.
  useEffect(() => {
    if (auto.current.reveal && scene && (sources.state === "done" || sources.state === "error")) {
      auto.current.reveal = false;
      void reveal();
    }
  }, [scene, sources.state, reveal]);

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
  const sat = useMemo(() => {
    const day = searched?.day.date;
    const all = satellite.state === "done" ? satellite.value : { s2: [], s1: [] };
    return {
      s2Days: new Set(all.s2.map((f) => f.properties.date)),
      s1Days: new Set(all.s1.map((f) => f.properties.date)),
      s2: all.s2.filter((f) => f.properties.date === day),
      s1: all.s1.filter((f) => f.properties.date === day),
    };
  }, [satellite, searched]);
  const cellLevel = result?.metadata.ais?.level === "cell";
  const matchedShare = counts.matched + counts.unmatched > 0 ? counts.matched / (counts.matched + counts.unmatched) : null;
  const reading = useMemo(() => {
    if (!result) return null;
    const inQueue = detections.filter((d) => queue === "high_recall" || d.properties.queue === "budget").map((d) => d.properties);
    const unmatched = inQueue.filter((p) => p.status === "unmatched");
    const corroborated = unmatched.filter((p) => p.gfw?.detected).length;
    const expected = result.metadata.ais_expectation?.same_time_of_day;
    const parts: string[] = [];
    if (expected?.share != null && matchedShare != null && expected.passes >= 3) {
      const gap = matchedShare - expected.share;
      parts.push(
        Math.abs(gap) <= 0.15
          ? `the AIS share is in line with what GFW sees here at this time of day (${pct(matchedShare)} against ${pct(expected.share)}), so it reflects the AIS picture, not the detector.`
          : gap < 0
            ? `the AIS share is ${pct(-gap)} below what GFW sees here at this time of day (${pct(matchedShare)} against ${pct(expected.share)}): small boats without AIS, clutter, or vessels the hourly presence missed.`
            : `the AIS share is above what GFW usually sees here at this time of day (${pct(matchedShare)} against ${pct(expected.share)}).`,
      );
    }
    if (unmatched.length && result.metadata.gfw_same_pass?.available) {
      parts.push(
        `${corroborated} of the ${unmatched.length} unmatched detections are vessels GFW's radar model also found, the strongest dark-vessel candidates; the other ${unmatched.length - corroborated} rest on our detector alone.`,
      );
    }
    return parts.length ? parts.join(" ") : null;
  }, [result, detections, queue, matchedShare]);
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
      satellite: { s2: sat.s2, s1: sat.s1 },
      queue,
      show,
      selectedId,
    }),
    [zone, searched, sceneId, aisBefore, aisAfter, detections, gfw, presence, sat, queue, show, selectedId],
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
        plan={plan}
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
          <div className="plan">
            <h3>Plan the zone with coverage</h3>
            <p className="muted small">For the map view and the date chosen below ({date}).</p>
            <label className="toggle">
              <input type="checkbox" checked={planShow.days} onChange={(e) => setPlanShow({ ...planShow, days: e.target.checked })} />
              <span className="glyph days" aria-hidden /> Sentinel-1 radar: days imaged, ±7 days
            </label>
            <label className="toggle">
              <input
                type="checkbox"
                checked={planShow.footprints}
                onChange={(e) => setPlanShow({ ...planShow, footprints: e.target.checked })}
              />
              <span className="glyph footprint" aria-hidden /> Sentinel-1 footprints on the date
            </label>
            <label className="toggle">
              <input type="checkbox" checked={planShow.density} onChange={(e) => setPlanShow({ ...planShow, density: e.target.checked })} />
              <span className="glyph dot" aria-hidden /> AIS data on the date (GFW, 0.1° cells)
            </label>
            {(planShow.days || planShow.footprints) && coverage.state === "loading" && <p className="muted small">Loading coverage…</p>}
            {(planShow.days || planShow.footprints) && coverage.state === "error" && <p className="warn small">{coverage.error}</p>}
            {(planShow.days || planShow.footprints) && coverage.state === "done" && (
              <>
                {planShow.days && coverage.value.max_days > 0 && (
                  <div className="ramp" aria-label="Days imaged legend">
                    <span>1 day</span>
                    <span className="bar" />
                    <span>{coverage.value.max_days} days</span>
                  </div>
                )}
                <p className="muted small">
                  {coverage.value.days_with_imagery} of {coverage.value.days_in_range} days ({coverage.value.start} to {coverage.value.end}) have
                  Sentinel-1 imagery somewhere in view; {coverage.value.footprints.length} acquisition(s) on {date}. Uncoloured sea is not imaged
                  in this period.
                </p>
              </>
            )}
            {planShow.density && density.state === "loading" && <p className="muted small">Loading AIS density…</p>}
            {planShow.density && density.state === "error" && <p className="warn small">{density.error}</p>}
            {planShow.density && density.state === "done" && (
              <p className="muted small">
                {density.value.cells.length} cells with AIS on {density.value.date}; darker means more vessel-hours.
                {density.value.note ? ` ${density.value.note}.` : ""} Where radar is imaged but AIS is sparse, expect few AIS matches.
              </p>
            )}
          </div>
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
                    title={`${d}: ${days.includes(d) ? "Sentinel-1 radar" : "no Sentinel-1"}${sat.s2Days.has(d) ? "; Sentinel-2 detections (GFW)" : ""}`}
                    onClick={() => {
                      setDate(d);
                      void runSearch(searched.area, d);
                    }}
                  >
                    {d.slice(8)}
                    {sat.s2Days.has(d) && <span className="dot" aria-hidden />}
                  </button>
                ))}
              </div>
              <p className="muted small legend">
                Outlined: Sentinel-1 radar. <span className="dot inline" aria-hidden /> Sentinel-2 vessel detections (GFW).
              </p>
              {searched.day.scenes.length === 0 ? (
                <p className="empty">
                  No Sentinel-1 imagery for this date and area. Days with radar are outlined above
                  {sat.s2Days.size > 0 ? `; Sentinel-2 detections exist on ${sat.s2Days.size} days of this fortnight.` : "."}
                </p>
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
              <div className="satellite">
                <h3>Other satellite looks (Global Fishing Watch)</h3>
                {satellite.state === "loading" && <p className="muted small">Loading GFW detections…</p>}
                {satellite.state === "error" && <p className="muted small">GFW detections unavailable: {satellite.error}</p>}
                {satellite.state === "done" && (
                  <>
                    <label className="toggle">
                      <input type="checkbox" checked={show.s2} onChange={(e) => setShow({ ...show, s2: e.target.checked })} />
                      <span className="glyph s2" aria-hidden /> Sentinel-2 optical, this day: {sat.s2.length} cells ({sat.s2Days.size} days
                      this fortnight)
                    </label>
                    <label className="toggle">
                      <input type="checkbox" checked={show.s1} onChange={(e) => setShow({ ...show, s1: e.target.checked })} />
                      <span className="glyph s1" aria-hidden /> Sentinel-1, GFW's model, this day: {sat.s1.length} cells ({sat.s1Days.size} days)
                    </label>
                    <p className="muted small">
                      GFW's own detections per 0.01° cell, as context. Filled cells were not matched to AIS by GFW.
                    </p>
                  </>
                )}
              </div>
            </>
          )}
        </section>

        {scene && (
          <section>
            <h2>3. AIS at the overpass</h2>
            {sources.state === "loading" && <p className="muted">Checking AIS sources…</p>}
            {sources.state === "error" && <p className="error">AIS sources could not be checked: {sources.error}</p>}
            {sources.state === "done" && (
              <div className="sources" role="radiogroup" aria-label="AIS source">
                {sources.value.map((s) => (
                  <label key={s.id} className="source">
                    <input type="radio" name="ais" checked={aisChoice === s.id} onChange={() => setAisChoice(s.id)} />
                    <span>
                      <strong>{s.label}</strong> <span className="tag">{s.level === "position" ? "vessel positions" : "cell level"}</span>
                      <span className="muted small block">{s.detail}</span>
                    </span>
                  </label>
                ))}
                <label className="source">
                  <input type="radio" name="ais" checked={aisChoice === "none"} onChange={() => setAisChoice("none")} />
                  <span>
                    <strong>No AIS</strong>
                    <span className="muted small block">Every detection is "insufficient AIS information".</span>
                  </span>
                </label>
              </div>
            )}
            {aisChoice === "danish" && ais.state === "loading" && <p className="muted">Loading AIS…</p>}
            {aisChoice === "danish" && ais.state === "error" && <p className="error">AIS could not be loaded: {ais.error}</p>}
            {aisChoice === "danish" && ais.state === "done" &&
              (ais.value.available ? (
                <p>
                  <strong>{aisBefore.length}</strong> AIS vessels in the area reported within ±30 min.
                </p>
              ) : (
                <p className="muted">{ais.value.message}</p>
              ))}
            <label className="toggle">
              <input type="checkbox" checked={show.presence} onChange={(e) => setShow({ ...show, presence: e.target.checked })} />
              GFW AIS presence in the overpass hour
            </label>
            {show.presence && presence.state === "loading" && <p className="muted">Loading GFW presence…</p>}
            {show.presence && presence.state === "error" && <p className="error">{presence.error}</p>}
            {show.presence && presence.state === "done" && (
              <p className="muted">
                {presence.value.length} hourly 0.01° cells with AIS presence (GFW){presence.value.length === 0 && aisChoice === "gfw-presence"
                  ? ": detections will be \"insufficient AIS information\" unless AIS is heard within 20 km."
                  : "."}
              </p>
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
            <div className="evidence">
              {result.metadata.ais_expectation && (
                <p>
                  <strong>AIS share to expect here:</strong> GFW matched {pct(result.metadata.ais_expectation.same_time_of_day.share)} of
                  its radar detections to AIS on {result.metadata.ais_expectation.same_time_of_day.passes} passes near{" "}
                  {result.metadata.ais_expectation.time_of_day_utc} UTC, and {pct(result.metadata.ais_expectation.all_passes.share)} on all{" "}
                  {result.metadata.ais_expectation.all_passes.passes} passes (last 60 days).
                </p>
              )}
              {matchedShare != null && (
                <p>
                  <strong>AIS share here:</strong> {pct(matchedShare)} of the moving detections in this queue (not fixed structures)
                  are matched to AIS.
                </p>
              )}
              {result.metadata.gfw_same_pass?.available && (
                <p>
                  <strong>GFW's radar model, same pass:</strong> {result.metadata.gfw_same_pass.vessels ?? 0} vessels, {result.metadata.gfw_same_pass.matched_by_gfw ?? 0}{" "}
                  matched to AIS by GFW. Our detections cover {result.metadata.gfw_same_pass.cells_with_our_detection ?? 0} of its{" "}
                  {result.metadata.gfw_same_pass.cells ?? 0} cells.
                  {result.metadata.gfw_same_pass.note ? ` ${result.metadata.gfw_same_pass.note}.` : ""}
                </p>
              )}
              {result.metadata.persistence && (
                <p>
                  <strong>Fixed-structure check:</strong> {result.metadata.persistence.persistent} of {result.metadata.persistence.checked} detections
                  reappear within {result.metadata.persistence.radius_m} m on{" "}
                  {result.metadata.persistence.references.map((r) => r.date).join(" or ") || "no other pass"}.
                </p>
              )}
              {reading && (
                <p className="reading">
                  <strong>Reading:</strong> {reading}
                </p>
              )}
              {result.metadata.evidence?.skipped && <p className="muted small">Evidence beyond AIS skipped: {result.metadata.evidence.skipped}.</p>}
              {result.metadata.evidence_errors && (
                <p className="warn small">Some checks failed: {Object.keys(result.metadata.evidence_errors).join(", ")}.</p>
              )}
            </div>
            <table className="counts">
              <tbody>
                <tr>
                  <td>{cellLevel ? "AIS presence cells, overpass hour" : "AIS-visible vessels"}</td>
                  <td>{cellLevel ? (result.metadata.ais?.cells_in_area ?? 0) : aisAfter.length || aisBefore.length}</td>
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
            {cellLevel && (
              <p className="note">
                AIS compared at cell level (GFW hourly presence), and vessel by vessel where GFW's radar model saw the same vessel.{" "}
                <strong>Matched</strong>: GFW matched the vessel to AIS, or an AIS vessel was in the same 0.01° cell that hour.{" "}
                <strong>Unmatched</strong>: neither, with AIS heard within 20 km. Hourly presence misses moving vessels: off Pingtan
                it matched 19 of 37 vessels GFW had matched, so cell-level "unmatched" overstates dark vessels in moving traffic.
              </p>
            )}
            <div className="row" role="radiogroup" aria-label="Queue">
              <label>
                <input type="radio" checked={queue === "budget"} onChange={() => setQueue("budget")} /> Budget queue
              </label>
              <label>
                <input type="radio" checked={queue === "high_recall"} onChange={() => setQueue("high_recall")} /> High-recall queue
              </label>
            </div>
            <details className="help">
              <summary>What are the two queues?</summary>
              <p className="muted small">{QUEUE_HELP}</p>
            </details>
            <div className="layers">
              <label className="toggle">
                <input type="checkbox" checked={show.detections} onChange={(e) => setShow({ ...show, detections: e.target.checked })} />
                Radar detections
              </label>
              {(aisAfter.length > 0 || aisBefore.length > 0) && (
                <label className="toggle">
                  <input type="checkbox" checked={show.ais} onChange={(e) => setShow({ ...show, ais: e.target.checked })} />
                  <span className="glyph ais" aria-hidden /> AIS vessels
                </label>
              )}
              {cellLevel && (
                <label className="toggle">
                  <input type="checkbox" checked={show.presence} onChange={(e) => setShow({ ...show, presence: e.target.checked })} />
                  <span className="glyph s2" aria-hidden /> GFW AIS presence cells, overpass hour
                </label>
              )}
              {gfw.length > 0 && (
                <label className="toggle">
                  <input type="checkbox" checked={show.gfw} onChange={(e) => setShow({ ...show, gfw: e.target.checked })} />
                  <span className="glyph gfw" aria-hidden /> GFW detections, matched to AIS by GFW ({gfw.length})
                </label>
              )}
            </div>
            <p className="note">{result.metadata.caution}</p>
            {job?.key && (
              <p>
                <a className="button" href={api.exportUrl(job.key)} download>
                  Export observation (.zip)
                </a>
                <span className="muted small block">
                  summary.md, every detection (CSV, GeoJSON), radar patches and image. A copy is kept in data/processed/exports/;
                  quote the observation id {job.key} to ask about it.
                </span>
              </p>
            )}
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
              {selected.properties.match_level === "cell" && selected.properties.ais_distance_m != null && (
                <>
                  <dt>Nearest AIS cell</dt>
                  <dd>{Math.round(selected.properties.ais_distance_m)} m (GFW presence, overpass hour)</dd>
                </>
              )}
              <dt>Distance to shore</dt>
              <dd>{selected.properties.shore_m == null ? "over 500 m" : `${selected.properties.shore_m} m`}</dd>
              <dt>GFW's radar model</dt>
              <dd>
                {selected.properties.gfw?.detected
                  ? selected.properties.gfw.matched_to_ais
                    ? `detected the same vessel and matched it to AIS${selected.properties.gfw.flag ? ` (${selected.properties.gfw.flag})` : ""}`
                    : "detected the same vessel; not matched to AIS"
                  : result?.metadata.gfw_same_pass?.available
                    ? "no GFW detection here"
                    : "not available for this pass"}
              </dd>
              <dt>Other passes</dt>
              <dd>
                {selected.properties.persistence
                  ? selected.properties.persistence.seen_on.length
                    ? `also detected on ${selected.properties.persistence.seen_on.join(", ")}: fixed structure or moored`
                    : `not seen on ${selected.properties.persistence.passes_checked} pass(es) checked: it moved`
                  : "not checked"}
              </dd>
              <dt>Result</dt>
              <dd>{job?.cached ? "Loaded from an earlier run" : "Computed now"}</dd>
            </dl>
            {result && (
              <div className="row">
                <button
                  onClick={() => {
                    void navigator.clipboard.writeText(detectionText(selected, result.metadata, job?.key)).then(() => {
                      setCopied(true);
                      setTimeout(() => setCopied(false), 1500);
                    });
                  }}
                >
                  {copied ? "Copied" : "Copy details"}
                </button>
                <button
                  onClick={() => {
                    const light = { ...selected, properties: { ...selected.properties, chip_png_base64: undefined } };
                    const blob = new Blob([JSON.stringify({ observation: job?.key, scene: result.metadata.scene, detection: light }, null, 2)], {
                      type: "application/json",
                    });
                    const a = document.createElement("a");
                    a.href = URL.createObjectURL(blob);
                    a.download = `detection-${selected.properties.rank}-${job?.key ?? "result"}.json`;
                    a.click();
                    URL.revokeObjectURL(a.href);
                  }}
                >
                  Download JSON
                </button>
              </div>
            )}
          </section>
        )}
      </aside>
    </div>
  );
}
