import L from "leaflet";
import "leaflet/dist/leaflet.css";
import type { MapPoint } from "./api";
import { escapeHtml } from "./format";
import { dayLabels, levelColor } from "./levels";
import { colorFor, ITALY_BOUNDS } from "./heat";
import * as state from "./state";

const heatCss = (ratio: number) => `rgb(${colorFor(ratio).map(Math.round).join(",")})`;

const TILES =
  "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}";

let map: L.Map;
let layer: L.LayerGroup;
let heatLayer: L.ImageOverlay | undefined;
let onPick: (stationId: string) => void;
let known = new Map<string, MapPoint>();

export function initMap(el: HTMLElement, onSelect: (stationId: string) => void): L.Map {
  onPick = onSelect;
  map = L.map(el, { zoomControl: false }).setView([42.3, 12.3], 6);
  L.control.zoom({ position: "bottomright" }).addTo(map);
  L.tileLayer(TILES, { maxZoom: 16, attribution: "Tiles © Esri" }).addTo(map);
  map.createPane("heat").style.zIndex = "350"; // above the tiles, under the markers
  layer = L.layerGroup().addTo(map);

  const wrap = el.parentElement!;
  wrap.appendChild(buildDayBar());
  wrap.appendChild(buildLegend());

  const fit = () => map.invalidateSize();
  new ResizeObserver(fit).observe(wrap);
  window.addEventListener("resize", fit);
  requestAnimationFrame(fit);
  return map;
}

let dayBar: HTMLElement | undefined;

/** Relabel the day bar from the server's date (the browser clock is only a first guess). */
export function setToday(iso: string): void {
  const labels = dayLabels(iso);
  dayBar?.querySelectorAll("button").forEach((b, i) => {
    b.textContent = labels[i];
  });
}

function buildDayBar(): HTMLElement {
  const bar = document.createElement("div");
  bar.className = "daybar seg";
  dayBar = bar;
  const labels = dayLabels(new Date());
  labels.forEach((text, i) => {
    const b = document.createElement("button");
    b.textContent = text;
    const day = i - 1; // the bar starts at "Ieri" (day -1)
    b.dataset.day = String(day);
    b.onclick = () => state.set({ day: day as state.AppState["day"] });
    bar.appendChild(b);
  });
  const sync = (s: state.AppState) =>
    bar.querySelectorAll("button").forEach((b) =>
      b.classList.toggle("on", Number(b.dataset.day) === s.day),
    );
  state.subscribe(sync);
  sync(state.get());
  return bar;
}

function buildLegend(): HTMLElement {
  const el = document.createElement("div");
  el.className = "maplegend";
  const grad = `linear-gradient(90deg,${heatCss(0)},${heatCss(0.6)} 25%,${heatCss(0.85)} 55%,${heatCss(1.05)} 75%,${heatCss(2)})`;
  el.innerHTML =
    `<div class="legrow">sotto limite<span class="legbar" style="background:${grad}"></span>sopra` +
    `<i style="background:${levelColor(null)}"></i>nessun dato</div>` +
    `<div class="legnote">grigio dove la stazione più vicina è oltre 80 km</div>`;
  return el;
}

export function flyTo(lat: number, lon: number, zoom: number): void {
  map.flyTo([lat, lon], zoom);
}

/** Fit the view to the given stations; returns false when none is on the map. */
export function fitStations(ids: string[]): boolean {
  const pts = ids.map((id) => known.get(id)).filter((p): p is MapPoint => p !== undefined);
  if (pts.length === 0) return false;
  map.flyToBounds(L.latLngBounds(pts.map((p) => [p.lat, p.lon] as [number, number])), { padding: [40, 40], maxZoom: 11 });
  return true;
}

/** Show the heat image under the markers (null removes it). */
export function setHeat(url: string | null): void {
  heatLayer?.remove();
  heatLayer = undefined;
  if (url === null) return;
  const b = ITALY_BOUNDS;
  heatLayer = L.imageOverlay(
    url,
    [
      [b.s, b.w],
      [b.n, b.e],
    ],
    { pane: "heat", interactive: false },
  ).addTo(map);
}

export function renderMarkers(points: MapPoint[]): void {
  layer.clearLayers();
  known = new Map(points.map((p) => [p.station_id, p]));
  const pollutant = state.get().pollutant;
  for (const p of points) {
    const value = p.value === null ? "n/d" : String(Math.round(p.value));
    L.circleMarker([p.lat, p.lon], {
      radius: 2.5,
      weight: 0.5,
      color: "#fff",
      opacity: 0.6,
      fillColor: levelColor(p.level),
      fillOpacity: 0.55,
    })
      .bindTooltip(escapeHtml(`${p.name} · ${pollutant} ${value}`))
      .on("click", () => onPick(p.station_id))
      .addTo(layer);
  }
}
