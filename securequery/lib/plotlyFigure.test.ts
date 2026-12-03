import { describe, expect, it } from "vitest";
import { buildPlotlyFigure } from "./plotlyFigure";
import type { AnalysisResult } from "./types";

function analysis(
  rows: AnalysisResult["chartData"],
  overrides: Partial<AnalysisResult> = {},
): AnalysisResult {
  return {
    id: "plotly-test",
    question: "Plot test data",
    headline: "Plot test data",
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

describe("buildPlotlyFigure", () => {
  it("creates grouped bar traces from chart-ready rows", () => {
    const figure = buildPlotlyFigure(
      analysis([
        { day: "1", count: 5, unit: "A" },
        { day: "2", count: 7, unit: "A" },
        { day: "1", count: 6, unit: "B" },
      ]),
      "BAR",
    );

    expect(figure.data).toMatchObject([
      { type: "bar", name: "A", x: ["1", "2"], y: [5, 7] },
      { type: "bar", name: "B", x: ["1", "2"], y: [6, null] },
    ]);
    expect(figure.layout.barmode).toBe("group");
  });

  it("supports pie and scatter trace formats", () => {
    const pie = buildPlotlyFigure(
      analysis(
        [{ day: "1", count: 5, unit: "A" }],
        { chartSeriesKey: undefined },
      ),
      "PIE",
    );
    const scatter = buildPlotlyFigure(
      analysis(
        [
          { day: "1", count: 5, unit: "A" },
          { day: "1", count: 6, unit: "B" },
        ],
        { chartSeriesKey: undefined },
      ),
      "SCATTER",
    );

    expect(pie.data[0]).toMatchObject({ type: "pie", labels: ["1"], values: [5] });
    expect(scatter.data[0]).toMatchObject({
      type: "scatter",
      mode: "markers",
      x: [1, 1],
      y: [5, 6],
    });
    expect(scatter.layout.xaxis).toMatchObject({ type: "linear" });
  });

  it("builds a heatmap matrix without replacing missing cells with zero", () => {
    const figure = buildPlotlyFigure(
      analysis([
        { day: "1", count: 2, unit: "A" },
        { day: "2", count: 3, unit: "A" },
        { day: "1", count: 5, unit: "B" },
      ]),
      "HEATMAP",
    );

    expect(figure.data[0]).toMatchObject({
      type: "heatmap",
      x: ["1", "2"],
      y: ["A", "B"],
      z: [[2, 3], [5, null]],
    });
  });

  it("renders grouped Kaplan–Meier curves as confidence-banded steps", () => {
    const figure = buildPlotlyFigure(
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

    expect(figure.data).toHaveLength(6);
    expect(figure.data[1]).toMatchObject({ type: "scatter", fill: "tonexty", x: [0, 10] });
    expect(figure.data[2]).toMatchObject({ type: "scatter", mode: "lines", x: [0, 10], y: [1, 0.9] });
    expect(figure.layout.yaxis).toMatchObject({ range: [0, 1], tickformat: ".0%" });
  });

  it("renders forest estimates with asymmetric intervals and a null line", () => {
    const figure = buildPlotlyFigure(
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

    expect(figure.data[0]).toMatchObject({
      type: "scatter",
      x: [1.8, 0.7],
      y: ["Older", "Younger"],
      error_x: { symmetric: false },
    });
    const firstTrace = figure.data[0];
    const intervals = firstTrace && "error_x" in firstTrace ? firstTrace.error_x : undefined;
    expect(intervals && "array" in intervals ? intervals.array : []).toEqual([
      expect.closeTo(0.8),
      expect.closeTo(0.2),
    ]);
    expect(intervals && "arrayminus" in intervals ? intervals.arrayminus : []).toEqual([
      expect.closeTo(0.6),
      expect.closeTo(0.3),
    ]);
    expect(figure.layout.xaxis).toMatchObject({ type: "log" });
    expect(figure.layout.shapes).toMatchObject([{ x0: 1, x1: 1, yref: "paper" }]);
  });
});

describe("sankey", () => {
  const rows = [
    { day: "Home", unit: "Home", count: 5 },
    { day: "Home", unit: "Rehab", count: 3 },
    { day: "ER", unit: "Home", count: 0 },
  ];
  it("draws one link per positive flow with separate source and target nodes", () => {
    const { data } = buildPlotlyFigure(analysis(rows, { chartSeriesKey: "unit" }), "SANKEY") as any;
    expect(data[0].type).toBe("sankey");
    expect(data[0].link.value).toEqual([5, 3]);
    expect(data[0].node.label).toEqual(["Home", "Home", "Rehab"]);
  });
  it("puts a long legend beside the plot, so it cannot run into the axis title", () => {
    const names = ["Medical ICU (MICU)", "Surgical ICU (SICU)", "Cardiac Care Unit", "Neuro ICU", "Coronary Care"];
    const rows = names.flatMap((unit) => ["a", "b"].map((day) => ({ day, count: 3, unit })));
    const many = buildPlotlyFigure(analysis(rows), "BAR").layout.legend;
    expect(many?.orientation).toBe("v");
    const few = buildPlotlyFigure(analysis(rows.filter((r) => r.unit === "Neuro ICU" || r.unit === "Coronary Care")), "BAR").layout.legend;
    expect(few?.orientation).toBe("h");
  });
  it("names the quartile lines and the measure in the legend of a histogram", () => {
    const bins = ["0-9", "10-19", "20-29", "30-39", "40-49", "50-59"];
    const rows = bins.map((day, i) => ({ day, count: [3, 8, 20, 30, 12, 4][i]! }));
    const { data, layout } = buildPlotlyFigure(analysis(rows, { chartSeriesKey: undefined, chartKind: "HISTOGRAM" }), "HISTOGRAM");
    expect(layout.showlegend).toBe(true);
    expect(data.map((trace) => (trace as { name?: string }).name)).toEqual(expect.arrayContaining(["Q1", "Median", "Q3"]));
  });
});
