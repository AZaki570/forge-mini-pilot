import { describe, expect, it } from "vitest";
import { medianBinIndex, missingnessOption } from "./insightsCharts";

describe("insightsCharts", () => {
  it("finds the bin holding the median observation", () => {
    expect(medianBinIndex([{ count: 1 }, { count: 5 }, { count: 1 }])).toBe(1);
    expect(medianBinIndex([])).toBe(-1);
  });

  it("only charts variables that actually have missing values", () => {
    const option = missingnessOption([
      { variable: "a", missing: 0, missingPct: 0, present: 10 },
      { variable: "b", missing: 3, missingPct: 30, present: 7 },
    ]);
    expect(option).toMatchObject({ yAxis: { data: ["b"] } });
  });
});
