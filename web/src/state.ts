import { POLLUTANTS, type Pollutant } from "./api";

export type AppState = {
  pollutant: Pollutant;
  day: -1 | 0 | 1 | 2 | 3 | 4;
  stationId: string | null;
  cams: boolean;
};

const KEY = "aria.pollutant";

function loadPollutant(): Pollutant {
  try {
    const v = localStorage.getItem(KEY);
    if (v && (POLLUTANTS as string[]).includes(v)) return v as Pollutant;
  } catch {
    /* storage unavailable */
  }
  return "PM10";
}

let current: AppState = { pollutant: loadPollutant(), day: 0, stationId: null, cams: false };
const listeners = new Set<(s: AppState) => void>();

export function get(): AppState {
  return current;
}

export function subscribe(fn: (s: AppState) => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function set(patch: Partial<AppState>): void {
  const prev = current;
  current = { ...current, ...patch };
  if (current.pollutant !== prev.pollutant) {
    try {
      localStorage.setItem(KEY, current.pollutant);
    } catch {
      /* storage unavailable */
    }
  }
  listeners.forEach((fn) => fn(current));
}
