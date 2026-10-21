import type { Level } from "./api";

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

export function dayLabels(today: Date): string[] {
  return [0, 1, 2, 3, 4].map((i) => {
    if (i === 0) return "Oggi";
    const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() + i);
    return `${WEEKDAYS[d.getDay()]} ${d.getDate()}`;
  });
}
