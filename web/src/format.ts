import type { Pollutant, StationCard } from "./api";

type Condition = StationCard["conditions"]["items"][number];
type History = NonNullable<StationCard["history"]>;

const MONTHS = [
  "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
  "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre",
];
const WEEKDAYS = ["Dom", "Lun", "Mar", "Mer", "Gio", "Ven", "Sab"];

const ESCAPES: Record<string, string> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

/** Escape a string for safe interpolation into HTML (text or attribute). */
export function escapeHtml(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ESCAPES[c]);
}

/** Integer µg/m³ (or "n/d" when missing). */
export function fmtValue(v: number | null | undefined): string {
  return v === null || v === undefined ? "n/d" : String(Math.round(v));
}

/** Probability in [0, 1] as "63%". */
export function fmtPercent(p: number): string {
  return `${Math.round(p * 100)}%`;
}

function parseIso(iso: string): { y: number; m: number; d: number } {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return { y, m, d };
}

export function parseIsoDate(iso: string): Date {
  const { y, m, d } = parseIso(iso);
  return new Date(y, m - 1, d);
}

/** "2026-10-31" + 1 -> "2026-11-01" (calendar days, local time, no DST drift). */
export function addDays(iso: string, n: number): string {
  const dt = parseIsoDate(iso);
  dt.setDate(dt.getDate() + n);
  const pad = (v: number) => String(v).padStart(2, "0");
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}`;
}

/** "2026-10-22" -> "Gio 22" (Italian weekday + day of month). */
export function dayLabel(iso: string): string {
  const dt = parseIsoDate(iso);
  return `${WEEKDAYS[dt.getDay()]} ${dt.getDate()}`;
}

/** "2026-10-21" -> "21/10/2026". */
export function fmtDate(iso: string): string {
  const { y, m, d } = parseIso(iso);
  return `${String(d).padStart(2, "0")}/${String(m).padStart(2, "0")}/${y}`;
}

/** "2026-10-21" -> "ottobre". */
export function monthName(iso: string): string {
  return MONTHS[parseIso(iso).m - 1];
}

const CONDITION_TEXT: Record<string, (pollutant: Pollutant) => string> = {
  rain: () => "Pioggia ≥ 5 mm",
  wind: () => "Vento medio ≥ 3 m/s",
  mixing: (p) =>
    `Rimescolamento dell'aria > ${p === "NO2" ? 600 : 800} m`,
  holiday: () => "Giorno festivo o weekend",
  cool: () => "Temperatura massima < 28 °C",
  cloudy: () => "Cielo nuvoloso (> 60%)",
};

export function conditionText(item: Condition, pollutant: Pollutant): string {
  const base = CONDITION_TEXT[item.key]?.(pollutant) ?? item.label;
  const when = item.forecast_date ? ` — previsto ${dayLabel(item.forecast_date)}` : " — non previsto";
  return `${base} (${Math.round(item.share * 100)}% dei casi)${when}`;
}

export function historySentence(history: History, month: string): string {
  const p = Math.round(history.percentile);
  return p >= 50
    ? `Peggio del ${p}% dei giorni di ${month} dal ${history.since_year}`
    : `Meglio del ${100 - p}% dei giorni di ${month} dal ${history.since_year}`;
}
