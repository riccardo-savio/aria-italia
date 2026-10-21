import { getMap, getStation, getStatus, POLLUTANTS } from "./api";
import { renderCard } from "./card";
import { initMap, renderMarkers } from "./map";
import * as state from "./state";
import "./styles.css";

const polEl = document.getElementById("pol")!;
const panel = document.getElementById("panel")!;
const statusEl = document.getElementById("status")!;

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
    if (mine === seq) renderMarkers(points);
  } catch (e) {
    if (mine === seq) statusEl.textContent = `Errore: ${(e as Error).message}`;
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

async function pollStatus(): Promise<void> {
  try {
    const st = await getStatus();
    statusEl.textContent =
      st.state === "updating" ? "Aggiornamento in corso…" :
      st.state === "error" ? `Errore: ${st.message ?? "aggiornamento non riuscito"}` : "";
    if (st.state === "updating") setTimeout(pollStatus, 2000);
  } catch {
    /* status is shown best-effort in this shell */
  }
}
void pollStatus();
