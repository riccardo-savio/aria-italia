import { getStatus, type Status } from "./api";

const pad = (n: number) => String(n).padStart(2, "0");
const hhmm = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const ddmm = (d: Date) => `${pad(d.getDate())}/${pad(d.getMonth() + 1)}`;
const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString();

/** Italian one-line description of the update status (empty when there is nothing to say). */
export function statusText(st: Status, now: Date = new Date()): string {
  const last = st.last_update ? new Date(st.last_update) : null;
  if (st.state === "updating") {
    const pct = st.progress !== null ? ` ${Math.round(st.progress * 100)}%` : "";
    return `Aggiornamento: ${st.step}…${pct}`;
  }
  if (st.state === "error") {
    const msg = st.message ?? "aggiornamento non riuscito";
    return last ? `${msg} · dati del ${ddmm(last)} ${hhmm(last)}` : msg;
  }
  if (!last) return "";
  return sameDay(last, now) ? `Aggiornato alle ${hhmm(last)}` : `Aggiornato il ${ddmm(last)} alle ${hhmm(last)}`;
}

/** Poll /api/status (2 s while updating, 60 s otherwise); call onDone when an update ends. */
export function initStatus(
  el: HTMLElement,
  onDone: () => void,
  onStatus: (st: Status) => void = () => {},
): void {
  let previous: Status["state"] | null = null;
  async function tick(): Promise<void> {
    let delay = 60_000;
    try {
      const st = await getStatus();
      el.textContent = statusText(st);
      el.classList.toggle("error", st.state === "error");
      onStatus(st);
      if (previous === "updating" && st.state !== "updating") onDone();
      previous = st.state;
      if (st.state === "updating") delay = 2_000;
    } catch {
      /* status is best-effort: keep the last text and retry */
    }
    setTimeout(tick, delay);
  }
  void tick();
}
