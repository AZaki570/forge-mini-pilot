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

describe("chart layout keeps text from overlapping", () => {
  const named = (names: string[]) =>
    names.map((name, i) => ({ group: name, rate: (i + 1) * 7 }));
  const bar = (names: string[], extra: Partial<AnalysisResult> = {}) =>
    buildEChartsOption(
      analysis(named(names), { chartXKey: "group", chartYKey: "rate", chartSeriesKey: undefined, ...extra }),
      "BAR",
    ) as unknown as {
      grid: { left: number; bottom: number };
      xAxis: { name?: string; axisLabel: { rotate: number; hideOverlap: boolean }; boundaryGap?: boolean };
      yAxis: { boundaryGap: [number, string] };
    };

  it("tilts long category names, keeps every one, and drops the axis title that would crowd them", () => {
    const option = bar(["Respiratory failure", "Sepsis and septic shock", "Post-surgical recovery", "Cardiac arrest"]);
    expect(option.xAxis.axisLabel.rotate).toBe(30);
    expect(option.xAxis.axisLabel.hideOverlap).toBe(false);
    expect(option.xAxis.name).toBeUndefined();
    expect(option.grid.left).toBeGreaterThan(40);
  });

  it("leaves short names flat and keeps the axis title", () => {
    const option = bar(["A", "B", "C"]);
    expect(option.xAxis.axisLabel.rotate).toBe(0);
    expect(option.xAxis.name).toBeTruthy();
  });

  it("leaves headroom above the tallest value for its label", () => {
    expect(bar(["A", "B", "C"]).yAxis.boundaryGap).toEqual([0, "14%"]);
  });

  it("truncates the title to the width it is given", () => {
    const option = buildEChartsOption(
      analysis(named(["A", "B", "C"]), { chartXKey: "group", chartYKey: "rate", chartSeriesKey: undefined, chartTitle: "A very long title" }),
      "BAR",
      { titleWidth: 240 },
    ) as unknown as { title: { textStyle: { width: number; overflow: string } } };
    expect(option.title.textStyle.width).toBe(240);
    expect(option.title.textStyle.overflow).toBe("truncate");
  });

  it("names pie slices on the chart and only adds a legend when there are many", () => {
    const pie = (count: number) =>
      buildEChartsOption(
        analysis(named(Array.from({ length: count }, (_, i) => `Slice ${i + 1}`)), { chartXKey: "group", chartYKey: "rate", chartSeriesKey: undefined }),
        "PIE",
      ) as unknown as { legend?: unknown; series: { label: { show: boolean } }[] };
    expect(pie(5).legend).toBeUndefined();
    expect(pie(5).series[0]!.label.show).toBe(true);
    expect(pie(12).legend).toBeDefined();
    expect(pie(12).series[0]!.label.show).toBe(false);
  });
});

describe("sankey", () => {
  const rows = [
    { day: "Home", unit: "Home", count: 5 },
    { day: "Home", unit: "Rehab", count: 3 },
    { day: "ER", unit: "Home", count: 2 },
    { day: "ER", unit: "Zero", count: 0 },
  ];
  it("keeps source and target nodes apart and drops empty flows", () => {
    const option = buildEChartsOption(analysis(rows, { chartSeriesKey: "unit" }), "SANKEY") as any;
    const series = option.series[0];
    expect(series.type).toBe("sankey");
    expect(series.links).toHaveLength(3);
    // "Home" is both a source and a target: two nodes, so no cycle
    expect(series.data.map((n: { name: string }) => n.name)).toEqual(expect.arrayContaining(["s|Home", "t|Home"]));
  });
  it("falls back to bars without a target column", () => {
    const option = buildEChartsOption(analysis(rows, { chartSeriesKey: undefined }), "SANKEY") as any;
    expect(option.series[0].type).toBe("bar");
  });
});

describe("histogram and share labels", () => {
  const bins = ["20-30", "30-40", "40-50", "50-60", "60-70"].map((age, i) => ({ day: age, count: [10, 10, 20, 5, 5][i]! }));
  it("draws touching bars with three quartile lines", () => {
    const option = buildEChartsOption(analysis(bins, { chartSeriesKey: undefined }), "HISTOGRAM") as any;
    const series = option.series[0];
    expect(series.type).toBe("bar");
    expect(series.barCategoryGap).toBe("0%");
    expect(series.markLine.data.map((d: { name: string }) => d.name)).toEqual(["Q1", "Median", "Q3"]);
  });
  it("labels bars of counts with their share", () => {
    const rows = [{ day: "Male", count: 420 }, { day: "Female", count: 280 }];
    const option = buildEChartsOption(analysis(rows, { chartSeriesKey: undefined }), "BAR") as any;
    expect(option.series[0].label.formatter({ value: 420 })).toBe("420 (60%)");
  });
});
