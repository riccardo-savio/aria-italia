import { describe, expect, it } from "vitest";
import { trendSvg } from "./chart";

const observed = [
  { date: "2026-10-19", value: 40 },
  { date: "2026-10-20", value: 55 },
];
const days = ["2026-10-21", "2026-10-22", "2026-10-23"].map((date, i) => ({
  date, q10: 30 + i, q50: 45 + i * 5, q90: 60 + i * 5, p_exceed: 0.3, level: "near" as const,
}));

describe("trendSvg", () => {
  it("labels the limit line and has no CAMS line without cams", () => {
    const svg = trendSvg(observed, days, 50);
    expect(svg).toContain("limite 50");
    expect(svg).not.toContain('class="cams"');
    expect(svg).toContain("stroke-dasharray=\"6 4\"");
    expect(svg).toContain("Gio 22");
  });
  it("draws the CAMS line when given", () => {
    const svg = trendSvg(observed, days, 50, [{ date: "2026-10-21", value: 42 }, { date: "2026-10-22", value: 44 }]);
    expect(svg).toContain('class="cams"');
  });
  it("draws observed data only when there is no forecast", () => {
    const svg = trendSvg(observed, [], 50);
    expect(svg).toContain("limite 50");
    expect(svg).not.toContain("previsione");
  });
});
