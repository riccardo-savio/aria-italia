import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SearchHit } from "./api";
import { createSearcher, nextIndex } from "./search";

const hit: SearchHit = { kind: "comune", label: "Forlì (FC)", lat: 44.2, lon: 12.0, station_ids: ["A"] };

describe("createSearcher", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("collapses three keystrokes into one request", async () => {
    const fetcher = vi.fn().mockResolvedValue([hit]);
    const onResults = vi.fn();
    const s = createSearcher(fetcher, onResults, 200);
    s.type("f");
    await vi.advanceTimersByTimeAsync(100);
    s.type("fo");
    await vi.advanceTimersByTimeAsync(100);
    s.type("for");
    await vi.advanceTimersByTimeAsync(199);
    expect(fetcher).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher).toHaveBeenCalledWith("for");
    expect(onResults).toHaveBeenLastCalledWith([hit]);
  });

  it("shows no dropdown and sends no request for an empty query", async () => {
    const fetcher = vi.fn();
    const onResults = vi.fn();
    const s = createSearcher(fetcher, onResults, 200);
    s.type("   ");
    await vi.advanceTimersByTimeAsync(500);
    expect(fetcher).not.toHaveBeenCalled();
    expect(onResults).toHaveBeenLastCalledWith([]);
  });

  it("ignores a slow answer that arrives after a newer query", async () => {
    let release: (h: SearchHit[]) => void = () => {};
    const fetcher = vi
      .fn()
      .mockImplementationOnce(() => new Promise<SearchHit[]>((r) => (release = r)))
      .mockResolvedValueOnce([]);
    const onResults = vi.fn();
    const s = createSearcher(fetcher, onResults, 200);
    s.type("mi");
    await vi.advanceTimersByTimeAsync(200);
    s.type("mil");
    await vi.advanceTimersByTimeAsync(200);
    release([hit]);
    await vi.advanceTimersByTimeAsync(0);
    expect(onResults).not.toHaveBeenCalledWith([hit]);
  });

  it("cancel() prevents a pending request and an in-flight answer", async () => {
    const fetcher = vi.fn().mockResolvedValue([hit]);
    const onResults = vi.fn();
    const s = createSearcher(fetcher, onResults, 200);
    s.type("mi");
    s.cancel();
    await vi.advanceTimersByTimeAsync(500);
    expect(fetcher).not.toHaveBeenCalled();
    let release: (h: SearchHit[]) => void = () => {};
    fetcher.mockImplementationOnce(() => new Promise<SearchHit[]>((r) => (release = r)));
    s.type("mil");
    await vi.advanceTimersByTimeAsync(200);
    s.cancel();
    release([hit]);
    await vi.advanceTimersByTimeAsync(0);
    expect(onResults).not.toHaveBeenCalledWith([hit]);
  });
});

describe("nextIndex", () => {
  it("starts at the first item going down and the last going up", () => {
    expect(nextIndex(-1, 1, 3)).toBe(0);
    expect(nextIndex(-1, -1, 3)).toBe(2);
  });
  it("wraps around and handles empty lists", () => {
    expect(nextIndex(2, 1, 3)).toBe(0);
    expect(nextIndex(0, -1, 3)).toBe(2);
    expect(nextIndex(-1, 1, 0)).toBe(-1);
  });
});
