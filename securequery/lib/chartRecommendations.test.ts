import { describe, expect, it } from "vitest";
import { pickRecommendedCharts } from "./chartRecommendations";

describe("pickRecommendedCharts", () => {
  it("returns at most four kinds and prefers stacked bar when grouped", () => {
    const out = pickRecommendedCharts({
      primaryKind: "BAR",
      chartData: [
        { x: "a", y: 1, s: "A" },
        { x: "b", y: 3, s: "A" },
        { x: "a", y: 2, s: "B" },
        { x: "b", y: 4, s: "B" },
      ],
      chartXKey: "x",
      chartYKey: "y",
      chartSeriesKey: "s",
    });
    expect(out).toHaveLength(4);
    expect(out).toContain("STACKED_BAR");
    expect(out).toContain("HEATMAP");
    expect(out[0]).toBe("STACKED_BAR");
  });

  it("offers donut for a short ungrouped category list", () => {
    const out = pickRecommendedCharts({
      primaryKind: "BAR",
      chartData: [
        { age: "18-39", bmi: 24 },
        { age: "40-59", bmi: 28 },
        { age: "60+", bmi: 27 },
      ],
      chartXKey: "age",
      chartYKey: "bmi",
    });
    expect(out).toHaveLength(4);
    expect(out).toContain("DONUT");
    expect(out).not.toContain("HEATMAP");
  });

  it("includes horizontal bar for long category axes", () => {
    const rows = Array.from({ length: 12 }, (_, i) => ({
      cat: `c${i}`,
      v: i,
    }));
    const out = pickRecommendedCharts({
      primaryKind: "BAR",
      chartData: rows,
      chartXKey: "cat",
      chartYKey: "v",
    });
    expect(out).toContain("HORIZONTAL_BAR");
  });
});

describe("pickRecommendedCharts shape detection", () => {
  const pick = (chartData: Record<string, string | number | null>[], x: string, y: string, series?: string) =>
    pickRecommendedCharts({ primaryKind: "BAR", chartData, chartXKey: x, chartYKey: y, chartSeriesKey: series });

  it("uses a line for dates even when the agent asked for a bar", () => {
    const rows = ["2024-01-01", "2024-02-01", "2024-03-01", "2024-04-01"].map((d, i) => ({ d, n: i + 3 }));
    expect(pick(rows, "d", "n")[0]).toBe("LINE");
  });

  it("uses a scatter for two numeric measures", () => {
    const rows = Array.from({ length: 20 }, (_, i) => ({ age: 30 + i, bmi: 20 + (i % 7) }));
    expect(pick(rows, "age", "bmi")[0]).toBe("SCATTER");
  });

  it("uses a donut when shares sum to 100", () => {
    const rows = [
      { grp: "A", pct: 50 },
      { grp: "B", pct: 30 },
      { grp: "C", pct: 20 },
    ];
    expect(pick(rows, "grp", "pct")[0]).toBe("DONUT");
  });

  it("uses horizontal bars for many or long labels", () => {
    const rows = Array.from({ length: 12 }, (_, i) => ({ dx: `Diagnosis group number ${i}`, n: i }));
    expect(pick(rows, "dx", "n")[0]).toBe("HORIZONTAL_BAR");
  });

  it("uses a heatmap for dense two-way grids and grouped bars for rates", () => {
    const grid = ["a", "b", "c", "d"].flatMap((x) => ["p", "q", "r", "s"].map((s) => ({ x, s, v: 1 })));
    expect(pick(grid, "x", "v", "s")[0]).toBe("HEATMAP");
    const rates = ["a", "b"].flatMap((x) => ["p", "q"].map((s) => ({ x, s, mean_rate: 0.2 })));
    expect(pick(rates, "x", "mean_rate", "s")[0]).toBe("BAR");
  });
});
