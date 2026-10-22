import type { Outline } from "./heat";

export type Pollutant = "PM10" | "PM2.5" | "NO2" | "O3";
export const POLLUTANTS: Pollutant[] = ["PM10", "PM2.5", "NO2", "O3"];
export type Level = "ok" | "near" | "over";
export type StationState = "ok" | "stale" | "no_model";

export type LimitInfo = {
  value: number;
  unit: string;
  label: string;
  statistic: "daily_mean" | "daily_max_hour" | "daily_max_8h";
  yearly_allowance: number;
  allowance_unit: "days" | "hours";
};
export type Limits = Record<Pollutant, LimitInfo>;

export type MapPoint = {
  station_id: string;
  name: string;
  comune: string | null;
  provincia: string | null;
  lat: number;
  lon: number;
  value: number | null;
  level: Level | null;
  state: StationState;
};

export type ForecastDay = {
  date: string;
  q10: number | null;
  q50: number | null;
  q90: number | null;
  p_exceed: number | null;
  level: Level | null;
};

export type StationCard = {
  station: {
    station_id: string;
    name: string;
    comune: string | null;
    provincia: string | null;
    lat: number;
    lon: number;
    area: string | null;
    type: string | null;
    siblings: { station_id: string; name: string }[];
  };
  /** Server date (UTC+01) the forecast days are relative to. */
  today: string;
  state: StationState;
  limit: { pollutant: Pollutant } & LimitInfo;
  days: ForecastDay[];
  observed: { date: string | null; value: number }[];
  exceedances: { count: number; allowed: number; unit: "days" | "hours" };
  history: {
    date: string;
    value: number;
    percentile: number;
    p25: number;
    p75: number;
    since_year: number;
    yearly_means: { year: number; mean: number }[];
  } | null;
  conditions: {
    status: "ok" | "already_ok" | "insufficient_data";
    items: { key: string; label: string; share: number; forecast_date: string | null }[];
  };
  when_improves: {
    status: "already_ok" | "date" | "not_in_horizon";
    date: string | null;
    probability: number | null;
  } | null;
};

export type SearchHit = {
  kind: "comune" | "provincia";
  label: string;
  lat: number;
  lon: number;
  station_ids: string[];
};

export type Status = {
  state: "idle" | "updating" | "done" | "error";
  step: string;
  progress: number | null;
  message: string | null;
  last_update: string | null;
  /** Server date (UTC+01): "Oggi" in the day bar. */
  today: string;
};

export type CamsPoint = { date: string; value: number };

async function get<T>(path: string, params: Record<string, string | number> = {}): Promise<T> {
  const qs = new URLSearchParams(
    Object.entries(params).map(([k, v]) => [k, String(v)]),
  ).toString();
  const res = await fetch(qs ? `${path}?${qs}` : path);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* body is not JSON */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const getOutline = () => get<Outline>("/italy.json");
export const getLimits = () => get<Limits>("/api/limits");
export const getMap = (pollutant: Pollutant, day: number) =>
  get<MapPoint[]>("/api/map", { pollutant, day });
export const getStation = (id: string, pollutant: Pollutant) =>
  get<StationCard>(`/api/station/${encodeURIComponent(id)}`, { pollutant });
/** Comune/province search; within each hit, stations measuring `pollutant` come first. */
export const search = (q: string, pollutant: Pollutant) =>
  get<SearchHit[]>("/api/search", { q, pollutant });
export const getStatus = () => get<Status>("/api/status");
export const getCams = (id: string, pollutant: Pollutant) =>
  get<CamsPoint[]>("/api/cams", { station_id: id, pollutant });
