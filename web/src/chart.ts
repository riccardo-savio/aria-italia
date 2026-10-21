import type { ForecastDay } from "./api";
import { dayLabel, escapeHtml, parseIsoDate } from "./format";

type Obs = { date: string | null; value: number };
type Cams = { date: string; value: number };

const W = 560;
const H = 210;
const PAD = 30;
const DAY_MS = 86_400_000;

/** Inline SVG trend: observed (grey), q50 (dashed blue) with q10-q90 band, limit line, optional CAMS. */
export function trendSvg(
  observed: Obs[],
  days: ForecastDay[],
  limit: number,
  cams?: Cams[],
): string {
  const obs = observed.filter((o): o is { date: string; value: number } => o.date !== null);
  const fc = days.filter((d) => d.q50 !== null);
  const dates = [...obs.map((o) => o.date), ...days.map((d) => d.date), ...(cams ?? []).map((c) => c.date)];
  if (dates.length === 0) return "";
  const t = (iso: string) => Math.round(parseIsoDate(iso).getTime() / DAY_MS);
  const t0 = Math.min(...dates.map(t));
  const span = Math.max(1, Math.max(...dates.map(t)) - t0);
  const x = (iso: string) => PAD + ((W - PAD * 2) * (t(iso) - t0)) / span;

  const values = [
    limit * 1.25,
    ...obs.map((o) => o.value),
    ...days.flatMap((d) => [d.q90, d.q50]).filter((v): v is number => v !== null),
    ...(cams ?? []).map((c) => c.value),
  ];
  const max = Math.max(...values) * 1.1;
  const y = (v: number) => H - PAD - ((H - PAD * 2) * v) / max;
  const pts = (rows: { date: string; v: number }[]) =>
    rows.map((r) => `${x(r.date).toFixed(1)},${y(r.v).toFixed(1)}`).join(" ");

  const band = days.filter((d) => d.q10 !== null && d.q90 !== null);
  const upper = band.map((d) => ({ date: d.date, v: d.q90 as number }));
  const lower = band.map((d) => ({ date: d.date, v: d.q10 as number })).reverse();

  const parts: string[] = [];
  parts.push(
    `<line x1="${PAD}" x2="${W - PAD}" y1="${y(limit).toFixed(1)}" y2="${y(limit).toFixed(1)}" stroke="#c0392b" stroke-dasharray="5 4"/>`,
    `<text x="${W - PAD}" y="${(y(limit) - 5).toFixed(1)}" text-anchor="end" font-size="11" fill="#c0392b">limite ${escapeHtml(String(Math.round(limit)))}</text>`,
  );
  if (band.length > 1) {
    parts.push(`<polygon points="${pts(upper)} ${pts(lower)}" fill="#2563eb22"/>`);
  }
  if (obs.length > 0) {
    parts.push(
      `<polyline points="${pts(obs.map((o) => ({ date: o.date, v: o.value })))}" fill="none" stroke="#374151" stroke-width="2.5"/>`,
    );
  }
  if (fc.length > 0) {
    parts.push(
      `<polyline points="${pts(fc.map((d) => ({ date: d.date, v: d.q50 as number })))}" fill="none" stroke="#2563eb" stroke-width="2.5" stroke-dasharray="6 4"/>`,
    );
  }
  if (cams && cams.length > 0) {
    parts.push(
      `<polyline class="cams" points="${pts(cams.map((c) => ({ date: c.date, v: c.value })))}" fill="none" stroke="#8b5cf6" stroke-width="2"/>`,
    );
  }
  for (const o of obs) parts.push(`<circle cx="${x(o.date).toFixed(1)}" cy="${y(o.value).toFixed(1)}" r="3" fill="#374151"/>`);
  for (const d of fc) parts.push(`<circle cx="${x(d.date).toFixed(1)}" cy="${y(d.q50 as number).toFixed(1)}" r="3" fill="#2563eb"/>`);

  const labelDates = [...new Set([...obs.map((o) => o.date), ...days.map((d) => d.date)])];
  const every = labelDates.length > 10 ? 2 : 1;
  labelDates.forEach((d, i) => {
    if (i % every === 0) {
      parts.push(
        `<text x="${x(d).toFixed(1)}" y="${H - 8}" font-size="10" text-anchor="middle" fill="#6b7280">${escapeHtml(dayLabel(d))}</text>`,
      );
    }
  });
  if (obs.length > 0) parts.push(`<text x="${PAD}" y="12" font-size="10" fill="#6b7280">misurato</text>`);
  if (fc.length > 0) parts.push(`<text x="${x(fc[0].date).toFixed(1)}" y="12" font-size="10" fill="#2563eb">previsione</text>`);

  return `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Andamento misurato e previsto">${parts.join("")}</svg>`;
}
