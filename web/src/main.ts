import { getMap, getStatus, POLLUTANTS } from "./api";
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

function renderPanel(s: state.AppState): void {
  if (s.stationId === null) {
    panel.innerHTML = `<div class="placeholder">Seleziona una stazione sulla mappa</div>`;
  }
}

let last: { pollutant?: string; day?: number } = {};
state.subscribe((s) => {
  polEl.querySelectorAll("button").forEach((b) =>
    b.classList.toggle("on", b.dataset.pollutant === s.pollutant),
  );
  if (s.pollutant !== last.pollutant || s.day !== last.day) {
    last = { pollutant: s.pollutant, day: s.day };
    void refreshMap(s);
  }
  renderPanel(s);
});
state.set({});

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
