import { describe, expect, it } from "vitest";
import type { Status } from "./api";
import { statusText } from "./status";

const base: Status = { state: "idle", step: "", progress: null, message: null, last_update: null, today: "2026-10-21" };
const now = new Date(2026, 9, 21, 15, 0);
const at = (d: number, h: number, m: number) => new Date(2026, 9, d, h, m).toISOString();

describe("statusText", () => {
  it("shows step and percent while updating", () => {
    expect(statusText({ ...base, state: "updating", step: "download EEA", progress: 0.4 }, now)).toBe(
      "Aggiornamento: download EEA… 40%",
    );
    expect(statusText({ ...base, state: "updating", step: "meteo", progress: null }, now)).toBe(
      "Aggiornamento: meteo…",
    );
  });

  it("shows the time when updated today and the date otherwise", () => {
    expect(statusText({ ...base, state: "done", last_update: at(21, 9, 5) }, now)).toBe("Aggiornato alle 09:05");
    expect(statusText({ ...base, state: "idle", last_update: at(19, 18, 30) }, now)).toBe(
      "Aggiornato il 19/10 alle 18:30",
    );
  });

  it("is empty when idle without a last update", () => {
    expect(statusText(base, now)).toBe("");
  });

  it("shows the error message with the age of the data", () => {
    expect(statusText({ ...base, state: "error", message: "EEA non raggiungibile", last_update: at(20, 7, 0) }, now)).toBe(
      "EEA non raggiungibile · dati del 20/10 07:00",
    );
    expect(statusText({ ...base, state: "error", message: "EEA non raggiungibile" }, now)).toBe(
      "EEA non raggiungibile",
    );
  });
});
