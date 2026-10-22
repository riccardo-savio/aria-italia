import { getMap, getStation, POLLUTANTS } from "./api";
import { renderCard } from "./card";
import { fitStations, flyTo, initMap, renderMarkers, setToday } from "./map";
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

let seq = 0;
async function refreshMap(s: state.AppState): Promise<void> {
  const mine = ++seq;
  try {
    const points = await getMap(s.pollutant, s.day);
    if (mine !== seq) return;
    renderMarkers(points);
    mapErr.hidden = true;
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
    void refreshMap(s);
    lastCard = { pollutant: s.pollutant, stationId: s.stationId };
    void refreshCard(s);
  },
  (st) => {
    if (st.today) setToday(st.today); // absent from an older running server
  },
);
