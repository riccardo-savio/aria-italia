import { describe, expect, it } from "vitest";
import { dayToIndex, indexToDay, nextPlayDay, playSequence, sliderStep } from "./dayslider";

describe("playSequence", () => {
  it("steps up to day 4", () => {
    expect(playSequence(1)).toEqual([2, 3, 4]);
    expect(playSequence(-1)).toEqual([0, 1, 2, 3, 4]);
  });
  it("wraps to yesterday when started at the last day", () => {
    expect(playSequence(4)).toEqual([-1, 0, 1, 2, 3, 4]);
  });
});

describe("nextPlayDay", () => {
  it("advances by one and wraps 4 to -1", () => {
    expect(nextPlayDay(0)).toBe(1);
    expect(nextPlayDay(4)).toBe(-1);
  });
});

describe("index <-> day", () => {
  it("maps slider steps 0..5 to days -1..4", () => {
    expect([0, 1, 2, 3, 4, 5].map(indexToDay)).toEqual([-1, 0, 1, 2, 3, 4]);
    expect([-1, 0, 1, 2, 3, 4].map(dayToIndex)).toEqual([0, 1, 2, 3, 4, 5]);
  });
});

describe("sliderStep", () => {
  it("reports the new day when the range moved (regression: drag/keys were ignored)", () => {
    expect(sliderStep(0, 3)).toEqual({ day: 2, changed: true });
    expect(sliderStep(4, 0)).toEqual({ day: -1, changed: true });
  });
  it("reports no change on the same step and clamps out-of-range input", () => {
    expect(sliderStep(1, 2)).toEqual({ day: 1, changed: false });
    expect(sliderStep(1, 9)).toEqual({ day: 4, changed: true });
    expect(sliderStep(1, -3)).toEqual({ day: -1, changed: true });
  });
});
