import { getLimits, getMap, getOutline, getStation, POLLUTANTS, type Limits } from "./api";
import { renderCard } from "./card";
import { initDaySlider } from "./dayslider";
import { dayLabels } from "./levels";
import { renderHeat, type Outline } from "./heat";
import { fitStations, flyTo, initMap, renderMarkers, setHeat } from "./map";
import { initSearch } from "./search";
import { initStatus } from "./status";
import * as state from "./state";
import "./styles.css";

const polEl = document.getElementById("pol")!;
const panel = document.getElementById("panel")!;
const statusEl = document.getElementById("status")!;
const mapErr = document.createElement("div");
mapErr.className = "maperror";
mapErr.hidden = true;
document.getElementById("mapwrap")!.appendChild(mapErr);

POLLUTANTS.forEach((p) => {
  const b = document.createElement("button");
  b.textContent = p;
  b.dataset.pollutant = p;
  b.onclick = () => state.set({ pollutant: p });
  polEl.appendChild(b);
});

initMap(document.getElementById("map")!, (stationId) => state.set({ stationId }));

// Heat images by "pollutant|day"; cleared when an update finishes (the data changed).
const heatCache = new Map<string, string>();
let outline: Promise<Outline> | undefined;
let limits: Promise<Limits> | undefined;

// /api/map responses by "pollutant|day": a drag, tick click or playback step fetches each once.
const pointsCache = new Map<string, Promise<Awaited<ReturnType<typeof getMap>>>>();
function pointsFor(s: state.AppState): Promise<Awaited<ReturnType<typeof getMap>>> {
  const key = `${s.pollutant}|${s.day}`;
  let p = pointsCache.get(key);
  if (!p) {
    p = getMap(s.pollutant, s.day);
    pointsCache.set(key, p);
    p.catch(() => pointsCache.delete(key));
  }
  return p;
}

async function heatFor(s: state.AppState, points: Awaited<ReturnType<typeof getMap>>): Promise<string> {
  const key = `${s.pollutant}|${s.day}`;
  const hit = heatCache.get(key);
  if (hit) return hit;
  outline ??= getOutline().catch((e) => ((outline = undefined), Promise.reject(e)));
  limits ??= getLimits().catch((e) => ((limits = undefined), Promise.reject(e)));
  const [o, l] = await Promise.all([outline, limits]);
  const pts = points.flatMap((p) =>
    p.value === null ? [] : [{ lat: p.lat, lon: p.lon, value: p.value }],
  );
  const url = renderHeat(pts, l[s.pollutant].value, o);
  heatCache.set(key, url);
  return url;
}

const daySlider = initDaySlider(document.getElementById("mapwrap")!, {
  labels: dayLabels(new Date()),
  value: state.get().day,
  onInput: (day) => {
    dragging = true;
    state.set({ day: day as state.AppState["day"] });
  },
  onChange: () => {
    dragging = false;
    return refreshMap(state.get());
  },
});

// While the slider is dragged the heat layer waits for the release (cached images show at once).
let dragging = false;
let seq = 0;
async function refreshMap(s: state.AppState): Promise<void> {
  const mine = ++seq;
  try {
    const points = await pointsFor(s);
    if (mine !== seq) return;
    renderMarkers(points);
    mapErr.hidden = true;
    if (dragging && !heatCache.has(`${s.pollutant}|${s.day}`)) return;
    try {
      const url = await heatFor(s, points);
      if (mine === seq) setHeat(url);
    } catch {
      if (mine === seq) setHeat(null); // the heat layer is decoration: markers still work
    }
  } catch (e) {
    if (mine !== seq) return;
    mapErr.textContent = `Errore: ${(e as Error).message}`;
    mapErr.hidden = false;
  }
}

let cardSeq = 0;
async function refreshCard(s: state.AppState): Promise<void> {
  const mine = ++cardSeq;
  if (s.stationId === null) {
    panel.replaceChildren();
    const ph = document.createElement("div");
    ph.className = "placeholder";
    ph.textContent = "Seleziona una stazione sulla mappa";
    panel.append(ph);
    return;
  }
  try {
    const data = await getStation(s.stationId, s.pollutant);
    if (mine === cardSeq) renderCard(panel, data, s);
  } catch (e) {
    if (mine === cardSeq) {
      panel.replaceChildren();
      const err = document.createElement("div");
      err.className = "placeholder";
      err.textContent = `Errore: ${(e as Error).message}`;
      panel.append(err);
    }
  }
}

let last: { pollutant?: string; day?: number } = {};
let lastCard: { pollutant?: string; stationId?: string | null } = {};
state.subscribe((s) => {
  polEl.querySelectorAll("button").forEach((b) =>
    b.classList.toggle("on", b.dataset.pollutant === s.pollutant),
  );
  daySlider.setValue(s.day);
  if (s.pollutant !== last.pollutant) dragging = false;
  if (s.pollutant !== last.pollutant || s.day !== last.day) {
    last = { pollutant: s.pollutant, day: s.day };
    void refreshMap(s);
  }
  if (s.pollutant !== lastCard.pollutant || s.stationId !== lastCard.stationId) {
    lastCard = { pollutant: s.pollutant, stationId: s.stationId };
    void refreshCard(s);
  }
});
// Deep link: ?station=<id> opens that station's card (also handy for screenshots).
const initial = new URLSearchParams(location.search).get("station");
state.set(initial ? { stationId: initial } : {});

initSearch(
  document.getElementById("search") as HTMLInputElement,
  (hit) => {
    // station_ids come ranked for the current pollutant: the first one is the default
    if (hit.kind === "comune") {
      if (hit.station_ids.length > 0) state.set({ stationId: hit.station_ids[0] });
      flyTo(hit.lat, hit.lon, 11);
    } else if (!fitStations(hit.station_ids)) {
      flyTo(hit.lat, hit.lon, 9);
    }
  },
  () => state.get().pollutant,
);

initStatus(
  statusEl,
  () => {
    const s = state.get();
    heatCache.clear();
    pointsCache.clear();
    dragging = false;
    void refreshMap(s);
    lastCard = { pollutant: s.pollutant, stationId: s.stationId };
    void refreshCard(s);
  },
  (st) => {
    if (st.today) daySlider.setLabels(dayLabels(st.today)); // absent from an older running server
  },
);
