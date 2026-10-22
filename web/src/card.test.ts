import { describe, expect, it } from "vitest";
import type { StationCard } from "./api";
import { stateMessage, todayTomorrowView } from "./card";

function cardData(patch: Partial<StationCard> = {}): StationCard {
  return {
    station: {
      station_id: "S1",
      name: "Stazione",
      comune: "Milano",
      provincia: "MI",
      lat: 45,
      lon: 9,
      area: null,
      type: null,
      siblings: [],
    },
    state: "ok",
    limit: {
      pollutant: "PM10",
      value: 50,
      unit: "µg/m³",
      label: "media giornaliera",
      statistic: "daily_mean",
      yearly_allowance: 35,
      allowance_unit: "days",
    },
    today: "2026-10-21",
    days: [],
    observed: [],
    exceedances: { count: 0, allowed: 35, unit: "days" },
    history: null,
    conditions: { status: "insufficient_data", items: [] },
    when_improves: null,
    ...patch,
  };
}

describe("stateMessage", () => {
  it("tells the owner to close the app before training", () => {
    expect(stateMessage(cardData({ state: "no_model" }))).toBe(
      "Modello non ancora addestrato: chiudi l'app ed esegui aria train",
    );
  });
  it("names the last measured day for stale stations", () => {
    const observed = [{ date: "2026-10-01", value: 10 }];
    expect(stateMessage(cardData({ state: "stale", observed }))).toBe("Nessun dato recente dal 01/10/2026");
  });
  it("is null when the forecast is usable", () => {
    expect(stateMessage(cardData())).toBeNull();
  });
});

const day = (date: string, q50: number) => ({ date, q10: q50 - 5, q50, q90: q50 + 5, p_exceed: 0.2, level: "ok" as const });

describe("todayTomorrowView", () => {
  it("takes today's and tomorrow's rows by date", () => {
    const v = todayTomorrowView(cardData({ days: [day("2026-10-21", 40), day("2026-10-22", 45)] }));
    expect(v.text).toBe("40 → 45");
    expect(v.missing).toEqual([]);
    expect(v.tomorrow?.q50).toBe(45);
  });
  it("never shows an older day as today: missing rows become a dash with their date", () => {
    const v = todayTomorrowView(cardData({ days: [day("2026-10-19", 99), day("2026-10-22", 45)] }));
    expect(v.text).toBe("— → 45");
    expect(v.missing).toEqual(["2026-10-21"]);
    const w = todayTomorrowView(cardData({ days: [day("2026-10-21", 40)] }));
    expect(w.text).toBe("40 → —");
    expect(w.missing).toEqual(["2026-10-22"]);
  });
  it("has nothing to show when neither day is forecast", () => {
    const v = todayTomorrowView(cardData({ days: [day("2026-10-25", 40)] }));
    expect(v.today).toBeUndefined();
    expect(v.tomorrow).toBeUndefined();
  });
});
