import { describe, expect, it } from "vitest";
import type { StationCard } from "./api";
import { stateMessage } from "./card";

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
