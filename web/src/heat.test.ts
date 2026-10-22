import { describe, expect, it } from "vitest";
import { colorFor, greyBlend, gridShape, interpolate, mercatorY } from "./heat";

const BOUNDS = { s: 35.4, n: 47.2, w: 6.4, e: 18.8 };

describe("gridShape", () => {
  it("has a column every step and rows uniform in Mercator y", () => {
    const g = gridShape(BOUNDS, 0.025);
    expect(g.width).toBe(496);
    const rows = Array.from({ length: g.height }, (_, y) => g.latOfRow(y));
    for (let i = 1; i < rows.length; i++) expect(rows[i]).toBeLessThan(rows[i - 1]);
    expect(g.latOfRow(0)).toBeGreaterThan(BOUNDS.n - 0.1);
    expect(g.latOfRow(0)).toBeLessThanOrEqual(BOUNDS.n);
    expect(g.latOfRow(g.height - 1)).toBeLessThan(BOUNDS.s + 0.1);
    const my = (y: number) => mercatorY(g.latOfRow(y));
    expect(my(0) - my(1)).toBeCloseTo(my(10) - my(11), 9);
    const expected = Math.round(
      (g.width * (mercatorY(BOUNDS.n) - mercatorY(BOUNDS.s))) /
        (((BOUNDS.e - BOUNDS.w) * Math.PI) / 180),
    );
    expect(g.height).toBe(expected);
  });
});

describe("interpolate", () => {
  it("returns the station value and distance for a single station", () => {
    const r = interpolate([{ lat: 45, lon: 9, value: 42 }], 45, 9.2);
    const km = 0.2 * 111 * Math.cos((45 * Math.PI) / 180);
    expect(r.value).toBeCloseTo(42, 6);
    expect(r.dmin).toBeCloseTo(km, 6);
  });
  it("averages two stations at equal distance", () => {
    const pts = [
      { lat: 45, lon: 9, value: 20 },
      { lat: 45, lon: 10, value: 60 },
    ];
    expect(interpolate(pts, 45, 9.5).value).toBeCloseTo(40, 6);
  });
  it("is null when no station is within 160 km", () => {
    const r = interpolate([{ lat: 40, lon: 9, value: 42 }], 45, 9);
    expect(r.value).toBeNull();
  });
});

describe("colorFor", () => {
  it("hits the stops", () => {
    expect(colorFor(0)).toEqual([46, 125, 50]);
    expect(colorFor(0.6)).toEqual([46, 125, 50]);
    expect(colorFor(0.85)).toEqual([224, 142, 11]);
    expect(colorFor(1.05)).toEqual([192, 57, 43]);
    expect(colorFor(2)).toEqual([150, 30, 30]);
  });
  it("clamps above 2 and interpolates between stops", () => {
    expect(colorFor(5)).toEqual([150, 30, 30]);
    expect(colorFor(0.725)[0]).toBeCloseTo((46 + 224) / 2, 6);
  });
});

describe("greyBlend", () => {
  it("leaves colour unchanged at 80 km and is fully grey at 120 km", () => {
    expect(greyBlend([46, 125, 50], 80)).toEqual([46, 125, 50]);
    expect(greyBlend([46, 125, 50], 120)).toEqual([160, 160, 160]);
    expect(greyBlend([0, 100, 200], 100)[0]).toBeCloseTo(80, 6);
  });
});
