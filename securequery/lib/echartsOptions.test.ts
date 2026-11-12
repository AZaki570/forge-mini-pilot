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

  it("builds heatmap cells and leaves missing category pairs blank", () => {
    const option = buildEChartsOption(
      analysis([
        { day: "1", count: 2, unit: "A" },
        { day: "2", count: 3, unit: "A" },
        { day: "1", count: 5, unit: "B" },
      ]),
      "HEATMAP",
    );

    expect(option).toMatchObject({
      visualMap: { min: 2, max: 5 },
      series: [{ type: "heatmap", data: [[0, 0, 2], [1, 0, 3], [0, 1, 5]] }],
    });
  });

  it("builds grouped Kaplan–Meier step curves with confidence bands", () => {
    const option = buildEChartsOption(
      analysis(
        [
          { time: 0, survival: 1, group: "A", low: 1, high: 1 },
          { time: 10, survival: 0.9, group: "A", low: 0.8, high: 0.97 },
          { time: 0, survival: 1, group: "B", low: 1, high: 1 },
          { time: 10, survival: 0.8, group: "B", low: 0.68, high: 0.89 },
        ],
        {
          chartKind: "KAPLAN_MEIER",
          chartXKey: "time",
          chartYKey: "survival",
          chartSeriesKey: "group",
          chartLowerKey: "low",
          chartUpperKey: "high",
        },
      ),
      "KAPLAN_MEIER",
    );

    expect(option).toMatchObject({
      xAxis: { type: "value" },
      yAxis: { min: 0, max: 1 },
      legend: { data: ["A", "B"] },
    });
    expect(option.series).toHaveLength(6);
    const series = Array.isArray(option.series) ? option.series : [];
    expect(series[0]).toMatchObject({
      name: "A",
      type: "line",
      step: "end",
      stack: "km-confidence-0",
    });
    expect(series[1]).toMatchObject({
      name: "A",
      type: "line",
      step: "end",
      stack: "km-confidence-0",
      areaStyle: { opacity: 0.14 },
    });
    expect(series[2]).toMatchObject({
      name: "A",
      type: "line",
      step: "end",
      data: [[0, 1], [10, 0.9]],
    });
  });

  it("renders forest confidence intervals and a reference line", () => {
    const option = buildEChartsOption(
      analysis(
        [
          { estimate: 1.8, subgroup: "Older", low: 1.2, high: 2.6 },
          { estimate: 0.7, subgroup: "Younger", low: 0.4, high: 0.9 },
        ],
        {
          chartKind: "FOREST",
          chartXKey: "estimate",
          chartYKey: "subgroup",
          chartSeriesKey: undefined,
          chartLowerKey: "low",
          chartUpperKey: "high",
          chartReferenceValue: 1,
          chartLogScale: true,
        },
      ),
      "FOREST",
    );

    expect(option).toMatchObject({
      xAxis: { type: "log" },
      yAxis: { type: "category", data: ["Older", "Younger"] },
      series: [{ type: "custom", markLine: { data: [{ xAxis: 1 }] } }],
    });
  });
});
