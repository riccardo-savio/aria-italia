import type { Level } from "./api";
import { parseIsoDate } from "./format";

const COLORS: Record<Level, string> = {
  ok: "#2e7d32",
  near: "#e08e0b",
  over: "#c0392b",
};
const NO_DATA = "#9ca3af";

export function levelColor(level: Level | null): string {
  return level ? COLORS[level] : NO_DATA;
}

const WEEKDAYS = ["Dom", "Lun", "Mar", "Mer", "Gio", "Ven", "Sab"];

/** Labels for yesterday (measured) and D+0..D+4; pass the server's ISO date so the browser clock does not matter. */
export function dayLabels(today: Date | string): string[] {
  if (typeof today === "string") today = parseIsoDate(today);
  return [-1, 0, 1, 2, 3, 4].map((i) => {
    if (i === 0) return "Oggi";
    if (i === -1) return "Ieri";
    const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() + i);
    return `${WEEKDAYS[d.getDay()]} ${d.getDate()}`;
  });
}
