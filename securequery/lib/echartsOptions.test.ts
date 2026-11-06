import { describe, expect, it } from "vitest";
import { buildEChartsOption } from "./echartsOptions";
import type { AnalysisResult } from "./types";

function analysis(
  rows: AnalysisResult["chartData"],
  overrides: Partial<AnalysisResult> = {},
): AnalysisResult {
  return {
    id: "chart-test",
    question: "Test chart",
    headline: "Test chart",
    interpretation: "",
    kpis: [
      { label: "Status", value: "success" },
      { label: "Rows", value: String(rows.length) },
      { label: "Tables", value: "1" },
      { label: "Answer", value: "—" },
    ],
    chartKind: "BAR",
    chartData: rows,
    chartXKey: "day",
    chartYKey: "count",
    chartSeriesKey: "unit",
    tableColumns: [],
    tableRows: [],
    sql: "SELECT ...",
    methodology: {
      testName: "SQL agent",
      testStatistic: "executed",
      degreesOfFreedom: "—",
      variableRoles: "",
    },
    compatibleCharts: ["BAR", "LINE", "PIE", "SCATTER"],
    ...overrides,
  };
}

describe("buildEChartsOption", () => {
  it("builds separate grouped bar series from chart-ready rows", () => {
    const option = buildEChartsOption(
      analysis([
        { day: "1", count: 5, unit: "A" },
        { day: "2", count: 7, unit: "A" },
        { day: "1", count: 6, unit: "B" },
        { day: "2", count: 8, unit: "B" },
      ]),
      "BAR",
    );

    expect(option).toMatchObject({
      legend: { bottom: 0 },
      xAxis: { data: ["1", "2"] },
      series: [
        { name: "A", type: "bar", data: [5, 7] },
        { name: "B", type: "bar", data: [6, 8] },
      ],
    });
  });

  it("uses grouped bars when a pie request includes a series dimension", () => {
    const option = buildEChartsOption(
      analysis([
        { day: "1", count: 5, unit: "A" },
        { day: "1", count: 6, unit: "B" },
      ]),
      "PIE",
    );

    expect(option).toMatchObject({
      series: [
        { name: "A", type: "bar", data: [5] },
        { name: "B", type: "bar", data: [6] },
      ],
    });
  });

  it("keeps numeric x values for scatter charts and pie categories for ungrouped charts", () => {
    const scatter = buildEChartsOption(
      analysis(
        [{ day: 1, count: 5, unit: "A" }],
        { chartSeriesKey: undefined },
      ),
      "SCATTER",
    );
    expect(scatter).toMatchObject({
      xAxis: { type: "value" },
      series: [{ type: "scatter", data: [[1, 5]] }],
    });

    const pie = buildEChartsOption(
      analysis(
        [{ day: "1", count: 5, unit: "A" }],
        { chartSeriesKey: undefined },
      ),
      "PIE",
    );
    expect(pie).toMatchObject({
      series: [{ type: "pie", data: [{ name: "1", value: 5 }] }],
    });
  });
});
