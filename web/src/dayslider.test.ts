import { describe, expect, it } from "vitest";
import { dayToIndex, indexToDay, nextPlayDay, playSequence } from "./dayslider";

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
