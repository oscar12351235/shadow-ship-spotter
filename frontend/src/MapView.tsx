import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useRef } from "react";
import { inQueue, STATUS_COLOR } from "./geo";
import type {
  AisDensity,
  AisPosition,
  AisVesselProps,
  BBox,
  Coverage,
  DetectionProps,
  GfwDetectionProps,
  GfwPredictionProps,
  PresenceProps,
  Queue,
  RadarOverlay,
  View,
} from "./types";

export interface MapLayers {
  zone: BBox | null;
  footprints: { id: string; geometry: GeoJSON.Geometry; selected: boolean }[];
  aisBefore: AisPosition[]; // shown before reveal: each vessel's report nearest the overpass
  aisAfter: GeoJSON.Feature<GeoJSON.Point, AisVesselProps>[]; // positioned at imaging time
  detections: GeoJSON.Feature<GeoJSON.Point, DetectionProps>[];
  gfw: GeoJSON.Feature<GeoJSON.Point, GfwPredictionProps>[];
  presence: GeoJSON.Feature<GeoJSON.Point, PresenceProps>[];
  // GFW's own detections on the chosen day, per 0.01° cell: Sentinel-2 optical and Sentinel-1.
  satellite: { s2: GeoJSON.Feature<GeoJSON.Point, GfwDetectionProps>[]; s1: GeoJSON.Feature<GeoJSON.Point, GfwDetectionProps>[] };
  queue: Queue;
  show: { ais: boolean; detections: boolean; gfw: boolean; presence: boolean; s2: boolean; s1: boolean };
  selectedId: string | null;
}

/** Planning layers, drawn before a zone is chosen: where Sentinel-1 looks and where AIS exists. */
export interface PlanLayers {
  coverage: Coverage | null;
  days: boolean;
  footprints: boolean;
  density: AisDensity | null;
}

interface Props {
  layers: MapLayers;
  plan: PlanLayers;
  drawing: boolean;
  initialView: { center: [number, number]; zoom: number };
  fitTo: { box: BBox; seq: number } | null; // zoom to a box whenever seq changes
  radar: RadarOverlay | null;
  view: View;
  onViewport: (b: BBox) => void;
  onZoneDrawn: (b: BBox) => void;
  onSelect: (id: string | null) => void;
}

const boundsToBBox = (b: L.LatLngBounds): BBox => [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()];

export function MapView({
  layers,
  drawing,
  initialView,
  fitTo,
  radar,
  view,
  plan,
  onViewport,
  onZoneDrawn,
  onSelect,
}: Props) {
  const host = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const tiles = useRef<L.TileLayer | null>(null);
  const overlay = useRef<L.ImageOverlay | null>(null);
  const groups = useRef<Record<string, L.LayerGroup>>({});
  const callbacks = useRef({ onViewport, onZoneDrawn, onSelect });
  callbacks.current = { onViewport, onZoneDrawn, onSelect };

  // Create the map once.
  useEffect(() => {
    if (!host.current || map.current) return;
    const m = L.map(host.current, { preferCanvas: true, zoomControl: true }).setView(
      initialView.center,
      initialView.zoom,
    );
    tiles.current = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 17,
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(m);
    for (const name of ["plan", "footprints", "zone", "presence", "satellite", "gfw", "ais", "detections", "draft"]) {
      groups.current[name] = L.layerGroup().addTo(m);
    }
    const report = () => callbacks.current.onViewport(boundsToBBox(m.getBounds()));
    m.on("moveend", report);
    m.on("click", () => callbacks.current.onSelect(null));
    report();
    map.current = m;
    return () => {
      m.remove();
      map.current = null;
    };
  }, [initialView]);

  useEffect(() => {
    if (!map.current || !fitTo) return;
    const [w, s, e, n] = fitTo.box;
    map.current.fitBounds(
      [
        [s, w],
        [n, e],
      ],
      { padding: [24, 24] },
    );
  }, [fitTo]);

  // Radar image of the zone: alone on a dark background, over the map, or hidden.
  useEffect(() => {
    const m = map.current;
    if (!m) return;
    overlay.current?.remove();
    overlay.current = null;
    const showRadar = !!radar && view !== "map";
    tiles.current?.setOpacity(showRadar && view === "radar" ? 0 : 1);
    m.getContainer().classList.toggle("radar-only", showRadar && view === "radar");
    if (showRadar && radar) {
      overlay.current = L.imageOverlay(radar.url, radar.bounds, {
        opacity: view === "radar" ? 1 : 0.85,
        attribution: "Contains modified Copernicus Sentinel data",
        interactive: false,
      }).addTo(m);
      overlay.current.bringToBack();
    }
  }, [radar, view]);

  // Planning layers: Sentinel-1 days imaged per cell, footprints on the date, AIS density.
  useEffect(() => {
    const g = groups.current.plan;
    if (!map.current || !g) return;
    g.clearLayers();
    const c = plan.coverage;
    if (c && plan.days && c.max_days > 0) {
      const canvas = document.createElement("canvas");
      canvas.width = c.width;
      canvas.height = c.height;
      const ctx = canvas.getContext("2d");
      if (ctx) {
        const img = ctx.createImageData(c.width, c.height);
        c.counts.forEach((row, y) =>
          row.forEach((v, x) => {
            if (!v) return;
            const i = 4 * (y * c.width + x);
            // One hue, light to dark with the number of days (#2a78d6).
            img.data.set([42, 120, 214, Math.round(255 * (0.12 + 0.6 * (v / c.max_days)))], i);
          }),
        );
        ctx.putImageData(img, 0, 0);
        const [w, s, e, n] = c.bbox;
        L.imageOverlay(
          canvas.toDataURL(),
          [
            [s, w],
            [n, e],
          ],
          { className: "pixelated", interactive: false },
        ).addTo(g);
      }
    }
    if (c && plan.footprints) {
      for (const f of c.footprints) {
        L.geoJSON(f.geometry as GeoJSON.GeoJsonObject, {
          style: { color: "#2a78d6", weight: 1.5, dashArray: "5 4", fill: false },
        })
          .bindTooltip(`${f.start_utc.slice(0, 16).replace("T", " ")} UTC · ${(f.platform ?? "").toUpperCase()} · ${f.orbit ?? ""}`)
          .addTo(g);
      }
    }
    if (plan.density) {
      // Dots, so they stay legible over the days shading.
      const most = Math.max(1, ...plan.density.cells.map((x) => x[2]));
      for (const [lon, lat, hours] of plan.density.cells) {
        const t = Math.log1p(hours) / Math.log1p(most);
        L.circleMarker([lat, lon], {
          radius: 1.5 + 2.5 * t,
          stroke: false,
          fillColor: "#6250d6",
          fillOpacity: 0.35 + 0.6 * t,
          interactive: false,
        }).addTo(g);
      }
    }
  }, [plan]);

  // Rectangle drawing: drag on the map while drawing mode is on.
  useEffect(() => {
    const m = map.current;
    if (!m || !drawing) return;
    m.dragging.disable();
    m.getContainer().style.cursor = "crosshair";
    let start: L.LatLng | null = null;
    let draft: L.Rectangle | null = null;
    const down = (e: L.LeafletMouseEvent) => {
      start = e.latlng;
    };
    const move = (e: L.LeafletMouseEvent) => {
      if (!start) return;
      const b = L.latLngBounds(start, e.latlng);
      if (draft) draft.setBounds(b);
      else draft = L.rectangle(b, { color: "#0b0b0b", weight: 1, dashArray: "4 4", fill: false }).addTo(groups.current.draft);
    };
    const up = (e: L.LeafletMouseEvent) => {
      if (!start) return;
      const b = L.latLngBounds(start, e.latlng);
      start = null;
      groups.current.draft.clearLayers();
      draft = null;
      if (b.getNorth() - b.getSouth() > 1e-4 && b.getEast() - b.getWest() > 1e-4) {
        callbacks.current.onZoneDrawn(boundsToBBox(b));
      }
    };
    m.on("mousedown", down);
    m.on("mousemove", move);
    m.on("mouseup", up);
    return () => {
      m.off("mousedown", down);
      m.off("mousemove", move);
      m.off("mouseup", up);
      m.dragging.enable();
      m.getContainer().style.cursor = "";
      groups.current.draft?.clearLayers();
    };
  }, [drawing]);

  // Redraw data layers whenever their inputs change.
  useEffect(() => {
    const g = groups.current;
    if (!map.current) return;
    for (const name of ["footprints", "zone", "presence", "satellite", "gfw", "ais", "detections"]) g[name].clearLayers();

    for (const f of layers.footprints) {
      L.geoJSON(f.geometry as GeoJSON.GeoJsonObject, {
        style: {
          color: f.selected ? "#0b0b0b" : "#52514e",
          weight: f.selected ? 2 : 1,
          dashArray: f.selected ? undefined : "3 4",
          fill: false,
        },
        interactive: false,
      }).addTo(g.footprints);
    }
    if (layers.zone) {
      const [w, s, e, n] = layers.zone;
      L.rectangle(
        [
          [s, w],
          [n, e],
        ],
        { color: "#0b0b0b", weight: 1.5, dashArray: "6 4", fill: false, interactive: false },
      ).addTo(g.zone);
    }
    if (layers.show.presence) {
      const most = Math.max(1, ...layers.presence.map((p) => p.properties.vessel_hours));
      for (const p of layers.presence) {
        const [lon, lat] = p.geometry.coordinates;
        L.rectangle(
          [
            [lat - 0.005, lon - 0.005],
            [lat + 0.005, lon + 0.005],
          ],
          {
            color: "#6250d6",
            weight: 0,
            fillOpacity: 0.15 + 0.5 * (p.properties.vessel_hours / most),
            interactive: true,
          },
        )
          .bindTooltip(
            `GFW AIS presence ${p.properties.hour_utc} UTC · ${p.properties.flag} · ${p.properties.vessels} vessel(s)`,
          )
          .addTo(g.presence);
      }
    }
    const cells = (features: GeoJSON.Feature<GeoJSON.Point, GfwDetectionProps>[], dashed: boolean, name: string) => {
      for (const f of features) {
        const [lon, lat] = f.geometry.coordinates;
        const p = f.properties;
        L.rectangle(
          [
            [lat - 0.005, lon - 0.005],
            [lat + 0.005, lon + 0.005],
          ],
          {
            color: "#6250d6",
            weight: 2,
            dashArray: dashed ? "3 3" : undefined,
            fill: !p.matched_to_ais,
            fillOpacity: 0.45,
          },
        )
          .bindTooltip(
            `${name}, ${p.date} · ${p.detections} detection(s) · ` +
              (p.matched_to_ais ? `matched to AIS by GFW${p.flag ? ` (${p.flag})` : ""}` : "not matched to AIS by GFW"),
          )
          .addTo(g.satellite);
      }
    };
    if (layers.show.s2) cells(layers.satellite.s2, false, "GFW Sentinel-2 optical detection");
    if (layers.show.s1) cells(layers.satellite.s1, true, "GFW Sentinel-1 radar detection");
    if (layers.show.gfw) {
      for (const f of layers.gfw) {
        const [lon, lat] = f.geometry.coordinates;
        L.circleMarker([lat, lon], { radius: 7, color: "#6250d6", weight: 2, fill: false })
          .bindTooltip(
            `GFW detection, matched to AIS by GFW: ${f.properties.gfw_category.replace("_", " ")}` +
              (f.properties.gfw_length_m ? ` · ${Math.round(f.properties.gfw_length_m)} m` : ""),
          )
          .addTo(g.gfw);
      }
    }
    if (layers.show.ais) {
      const ais = layers.aisAfter.length
        ? layers.aisAfter.map((f) => ({
            lat: f.geometry.coordinates[1],
            lon: f.geometry.coordinates[0],
            label: `AIS ${f.properties.mmsi}${f.properties.name ? ` ${f.properties.name}` : ""} · ${f.properties.position}, report ${f.properties.report_gap_s} s away · ${f.properties.detected ? "detected by radar" : "not detected"}`,
          }))
        : layers.aisBefore.map((p) => ({
            lat: p.lat,
            lon: p.lon,
            label: `AIS ${p.mmsi}${p.name ? ` ${p.name}` : ""}${p.sog_kn != null ? ` · ${p.sog_kn} kn` : ""}`,
          }));
      for (const a of ais) {
        L.circleMarker([a.lat, a.lon], { radius: 4, color: "#0b0b0b", weight: 1, fillColor: "#fcfcfb", fillOpacity: 1 })
          .bindTooltip(a.label)
          .addTo(g.ais);
      }
    }
    if (layers.show.detections) {
      for (const f of layers.detections) {
        if (!inQueue(f.properties, layers.queue)) continue;
        const [lon, lat] = f.geometry.coordinates;
        const selected = f.properties.id === layers.selectedId;
        L.circleMarker([lat, lon], {
          radius: selected ? 9 : 6,
          color: selected ? "#0b0b0b" : "#fcfcfb",
          weight: 2,
          fillColor: STATUS_COLOR[f.properties.status],
          fillOpacity: 1,
        })
          .on("click", (e) => {
            L.DomEvent.stopPropagation(e);
            callbacks.current.onSelect(f.properties.id);
          })
          .addTo(g.detections);
      }
    }
  }, [layers]);

  return <div ref={host} className="map" role="application" aria-label="Map" />;
}
