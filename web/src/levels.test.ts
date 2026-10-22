import { describe, expect, it } from "vitest";
import { dayLabels, levelColor } from "./levels";

describe("levelColor", () => {
  it("maps each level to its colour", () => {
    expect(levelColor("ok")).toBe("#2e7d32");
    expect(levelColor("near")).toBe("#e08e0b");
    expect(levelColor("over")).toBe("#c0392b");
  });
  it("uses grey when there is no level", () => {
    expect(levelColor(null)).toBe("#9ca3af");
  });
});

describe("dayLabels", () => {
  it("returns Italian labels starting from today", () => {
    expect(dayLabels(new Date("2026-10-21"))).toEqual([
      "Ieri",
      "Oggi",
      "Gio 22",
      "Ven 23",
      "Sab 24",
      "Dom 25",
    ]);
  });
});

describe("dayLabels from the server date", () => {
  it("labels from an ISO date, independent of the browser clock", () => {
    expect(dayLabels("2026-10-31")).toEqual(["Ieri", "Oggi", "Dom 1", "Lun 2", "Mar 3", "Mer 4"]);
  });
});
