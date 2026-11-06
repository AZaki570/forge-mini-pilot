import { describe, expect, it } from "vitest";
import { mapAgentResultToAnalysis, type FinalResultPayload } from "./agentClient";

function result(
  overrides: Partial<FinalResultPayload> = {},
): FinalResultPayload {
  return {
    status: "success",
    question: "Compare average age by sex and unit",
    task_type: "both",
    answer: { type: "table", title: "Average age" },
    data: {
      columns: [
        { key: "sex", label: "Sex", data_type: "string" },
        { key: "mean_age", label: "Mean age", data_type: "number" },
        { key: "unit", label: "Unit", data_type: "string" },
      ],
      rows: [
        { sex: "Female", mean_age: 66.2, unit: "A" },
        { sex: "Male", mean_age: 61.4, unit: "A" },
      ],
      row_count: 2,
      truncated: false,
    },
    presentation: {
      type: "pie",
      x_axis: "sex",
      y_axis: "mean_age",
      color_series: "unit",
      title: "Average age by sex",
    },
    metadata: { sql: "SELECT sex, AVG(age_years) AS mean_age, unit ...", verified: true },
    ...overrides,
  };
}

describe("mapAgentResultToAnalysis", () => {
  it("preserves chart keys and avoids grouped pie charts that drop the series", () => {
    const mapped = mapAgentResultToAnalysis(result(), "Compare average age by sex and unit");

    expect(mapped.taskType).toBe("both");
    expect(mapped.chartKind).toBe("BAR");
    expect(mapped.compatibleCharts).toEqual(["BAR", "LINE", "SCATTER"]);
    expect(mapped.chartXKey).toBe("sex");
    expect(mapped.chartYKey).toBe("mean_age");
    expect(mapped.chartSeriesKey).toBe("unit");
    expect(mapped.chartData).toHaveLength(2);
  });

  it("keeps SQL-only results available as data without enabling a chart", () => {
    const payload = result({
      task_type: "sql_only",
      presentation: { type: "table", x_axis: "sex", y_axis: "mean_age" },
    });
    const mapped = mapAgentResultToAnalysis(payload, payload.question);

    expect(mapped.taskType).toBe("sql_only");
    expect(mapped.chartData).toHaveLength(2);
    expect(mapped.compatibleCharts).toEqual([]);
  });
});
