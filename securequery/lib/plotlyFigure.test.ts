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
});
