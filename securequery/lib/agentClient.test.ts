import { describe, expect, it } from "vitest";
import { agentUnavailableResult, canRate, mapAgentResultToAnalysis, type FinalResultPayload } from "./agentClient";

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

  it("maps an agreed cross-check", () => {
    const payload = result({
      metadata: {
        sql: "SELECT 1",
        verified: true,
        cross_check: { status: "agreed", reason: null, rounds: 1 },
      },
    });
    const mapped = mapAgentResultToAnalysis(payload, payload.question);

    expect(mapped.crossCheck).toEqual({ status: "agreed", reason: null, rounds: 1 });
    expect(mapped.chartData).toHaveLength(2);
  });

  it("maps a disagreed cross-check and drops every answer value", () => {
    const payload = result({
      status: "error",
      error: "I couldn't verify this answer.",
      metadata: {
        sql: "SELECT 1",
        verified: false,
        cross_check: {
          status: "disagreed",
          reason: "Two independent checks got different results.",
          rounds: 3,
        },
      },
    });
    const mapped = mapAgentResultToAnalysis(payload, payload.question);

    expect(mapped.crossCheck?.status).toBe("disagreed");
    expect(mapped.headline).toBe("I couldn't verify this answer.");
    expect(mapped.interpretation).toBe("Two independent checks got different results.");
    expect(mapped.chartData).toEqual([]);
    expect(mapped.tableRows).toEqual([]);
    expect(mapped.compatibleCharts).toEqual([]);
    expect(mapped.kpis.find((kpi) => kpi.label === "Answer")?.value).toBe("—");
    expect(mapped.sql).toContain("SELECT 1");
  });

  it("treats a missing cross-check as null", () => {
    const mapped = mapAgentResultToAnalysis(result(), "q");
    expect(mapped.crossCheck).toBeNull();
  });
});


describe("agentUnavailableResult", () => {
  it("shows no numbers when the checked answer could not be produced", () => {
    const shown = agentUnavailableResult("How many patients were ventilated?");

    expect(shown.question).toBe("How many patients were ventilated?");
    expect(shown.headline).toBe("I couldn't get a checked answer");
    expect(shown.chartData).toEqual([]);
    expect(shown.tableRows).toEqual([]);
    expect(shown.compatibleCharts).toEqual([]);
    expect(shown.kpis.every((kpi) => kpi.value === "—")).toBe(true);
    expect(shown.crossCheck?.status).toBe("not_checked");
  });
});


describe("rating answers", () => {
  const withCheck = (status: "agreed" | "disagreed" | "not_checked") =>
    mapAgentResultToAnalysis(
      result({
        metadata: { sql: "SELECT 1", verified: true, answer_id: status === "agreed" ? "abc123" : null,
          cross_check: { status, reason: null, rounds: 1 } },
      }),
      "q",
    );

  it("offers thumbs only on answers both checks agreed on", () => {
    expect(canRate(withCheck("agreed"))).toBe(true);
    expect(canRate(withCheck("disagreed"))).toBe(false);
    expect(canRate(withCheck("not_checked"))).toBe(false);
    expect(canRate(agentUnavailableResult("q"))).toBe(false);
  });

  it("keeps the server's answer id for rating", () => {
    expect(withCheck("agreed").answerId).toBe("abc123");
  });

  it("offers no thumbs when the server gave no answer id", () => {
    const noId = mapAgentResultToAnalysis(
      result({ metadata: { sql: "SELECT 1", verified: true, cross_check: { status: "agreed", reason: null, rounds: 1 } } }),
      "q",
    );
    expect(canRate(noId)).toBe(false);
  });
});
