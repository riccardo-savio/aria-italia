import { describe, expect, it } from "vitest";
import { addDays, conditionText, escapeHtml, fmtPercent, fmtValue, historySentence } from "./format";

const base = { share: 0.81, label: "rain ≥ 5 mm" };
const hist = (percentile: number) => ({
  date: "2026-10-20", value: 60, percentile, p25: 20, p75: 40, since_year: 2015, yearly_means: [],
});

describe("historySentence", () => {
  it("says worse than when the percentile is at least 50", () => {
    expect(historySentence(hist(91), "ottobre")).toBe("Peggio del 91% dei giorni di ottobre dal 2015");
  });
  it("says better than when the percentile is below 50", () => {
    expect(historySentence(hist(30), "ottobre")).toBe("Meglio del 70% dei giorni di ottobre dal 2015");
  });
});

describe("conditionText", () => {
  it("names the forecast day when the condition is expected", () => {
    const item = { ...base, key: "rain", forecast_date: "2026-10-23" };
    expect(conditionText(item, "PM10")).toBe("Pioggia ≥ 5 mm (81% dei casi) — previsto Ven 23");
  });
  it("says not expected without a forecast date", () => {
    const item = { ...base, key: "rain", forecast_date: null };
    expect(conditionText(item, "PM10")).toBe("Pioggia ≥ 5 mm (81% dei casi) — non previsto");
  });
  it("uses the pollutant specific mixing height", () => {
    const item = { ...base, key: "mixing", share: 0.5, forecast_date: null };
    expect(conditionText(item, "NO2")).toContain("> 600 m");
    expect(conditionText(item, "PM2.5")).toContain("> 800 m");
  });
});

describe("format helpers", () => {
  it("rounds values and percentages", () => {
    expect(fmtValue(34.6)).toBe("35");
    expect(fmtValue(null)).toBe("n/d");
    expect(fmtPercent(0.634)).toBe("63%");
  });
  it("escapes HTML", () => {
    expect(escapeHtml(`<img src=x onerror="a">&'`)).toBe("&lt;img src=x onerror=&quot;a&quot;&gt;&amp;&#39;");
  });
});

describe("addDays", () => {
  it("adds calendar days to an ISO date across month ends", () => {
    expect(addDays("2026-10-31", 1)).toBe("2026-11-01");
    expect(addDays("2026-10-21", 0)).toBe("2026-10-21");
  });
});
