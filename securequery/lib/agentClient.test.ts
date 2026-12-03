import { describe, expect, it } from "vitest";
import { canRate, mapAgentResultToAnalysis, scopeApplied, type FinalResultPayload } from "./agentClient";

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
    const base = result();
    const payload = result({
      data: {
        ...base.data!,
        rows: [
          { sex: "Female", mean_age: 66.2, unit: "A" },
          { sex: "Male", mean_age: 61.4, unit: "A" },
          { sex: "Female", mean_age: 58.9, unit: "B" },
          { sex: "Male", mean_age: 63.7, unit: "B" },
        ],
        row_count: 4,
      },
    });
    const mapped = mapAgentResultToAnalysis(payload, "Compare average age by sex and unit");

    expect(mapped.taskType).toBe("both");
    expect(mapped.chartKind).toBe("BAR");
    expect(mapped.compatibleCharts).toHaveLength(4);
    expect(mapped.compatibleCharts).toContain("BAR");
    expect(mapped.chartXKey).toBe("sex");
    expect(mapped.chartYKey).toBe("mean_age");
    expect(mapped.chartSeriesKey).toBe("unit");
    expect(mapped.chartData).toHaveLength(4);
  });

  it("keeps tabular-only presentation as data without enabling a chart", () => {
    const payload = result({
      presentation: { type: "table", x_axis: "sex", y_axis: "mean_age" },
    });
    const mapped = mapAgentResultToAnalysis(payload, payload.question);

    expect(mapped.taskType).toBe("both");
    expect(mapped.chartData).toHaveLength(2);
    expect(mapped.compatibleCharts).toEqual([]);
  });

  it("maps a requested heatmap through to the existing chart renderer", () => {
    const payload = result({
      presentation: {
        type: "heatmap",
        x_axis: "sex",
        y_axis: "mean_age",
        color_series: "unit",
        title: "Average age by sex and unit",
      },
      data: {
        columns: [
          { key: "sex", label: "Sex", data_type: "string" },
          { key: "mean_age", label: "Mean age", data_type: "number" },
          { key: "unit", label: "Unit", data_type: "string" },
        ],
        rows: [
          { sex: "Female", mean_age: 66.2, unit: "A" },
          { sex: "Female", mean_age: 68.1, unit: "B" },
          { sex: "Male", mean_age: 61.4, unit: "A" },
          { sex: "Male", mean_age: 63.3, unit: "B" },
        ],
        row_count: 4,
        truncated: false,
      },
    });

    const mapped = mapAgentResultToAnalysis(payload, payload.question);

    expect(mapped.chartKind).toBe("HEATMAP");
    expect(mapped.chartSeriesKey).toBe("unit");
    expect(mapped.compatibleCharts).toContain("HEATMAP");
  });

  it("maps area and stacked bar specifications", () => {
    const area = result({
      presentation: { type: "area", x_axis: "day", y_axis: "mean_age" },
      data: {
        columns: [
          { key: "day", label: "Day", data_type: "number" },
          { key: "mean_age", label: "Mean age", data_type: "number" },
        ],
        rows: [
          { day: 1, mean_age: 64 },
          { day: 2, mean_age: 65 },
          { day: 3, mean_age: 67 },
          { day: 4, mean_age: 70 },
        ],
        row_count: 4,
        truncated: false,
      },
    });
    const stacked = result({
      presentation: {
        type: "stacked_bar",
        x_axis: "sex",
        y_axis: "mean_age",
        color_series: "unit",
      },
      data: {
        columns: [
          { key: "sex", label: "Sex", data_type: "string" },
          { key: "mean_age", label: "Mean age", data_type: "number" },
          { key: "unit", label: "Unit", data_type: "string" },
        ],
        rows: [
          { sex: "Female", mean_age: 66.2, unit: "A" },
          { sex: "Female", mean_age: 68.1, unit: "B" },
          { sex: "Male", mean_age: 61.4, unit: "A" },
          { sex: "Male", mean_age: 63.3, unit: "B" },
        ],
        row_count: 4,
        truncated: false,
      },
    });

    expect(mapAgentResultToAnalysis(area, area.question).chartKind).toBe("AREA");
    // The visualization agent's choice leads.
    expect(mapAgentResultToAnalysis(stacked, stacked.question).chartKind).toBe("STACKED_BAR");
  });

  it("lets data shape lead when the backend chart was only a fallback guess", () => {
    const rows = ["2024-01-01", "2024-02-01", "2024-03-01", "2024-04-01"].map((month, i) => ({
      month,
      admissions: 10 + i * 4,
    }));
    const data = {
      columns: [
        { key: "month", label: "Month", data_type: "string" },
        { key: "admissions", label: "Admissions", data_type: "number" },
      ],
      rows,
      row_count: rows.length,
      truncated: false,
    };
    const inferred = result({
      data,
      presentation: { type: "bar", x_axis: "month", y_axis: "admissions", source: "inferred" },
    });
    const chosen = result({
      data,
      presentation: { type: "bar", x_axis: "month", y_axis: "admissions", source: "model" },
    });
    expect(mapAgentResultToAnalysis(inferred, inferred.question).chartKind).toBe("LINE");
    // A model's explicit choice stays primary.
    expect(mapAgentResultToAnalysis(chosen, chosen.question).chartKind).toBe("BAR");
  });

  it("leads with the data-shape chart kind when the server only inferred the chart", () => {
    const rows = ["2024-01", "2024-02", "2024-03", "2024-04"].map((month, i) => ({ month, admissions: 10 + i }));
    const payload = result({
      data: {
        columns: [
          { key: "month", label: "Month", data_type: "string" },
          { key: "admissions", label: "Admissions", data_type: "number" },
        ],
        rows,
        row_count: rows.length,
        truncated: false,
      },
      presentation: {
        type: "bar",
        x_axis: "month",
        y_axis: "admissions",
        source: "inferred",
      },
    });
    const mapped = mapAgentResultToAnalysis(payload, payload.question);
    expect(mapped.chartKind).toBe("LINE");
  });

  it("maps Kaplan–Meier inputs and confidence-band columns", () => {
    const payload = result({
      presentation: {
        type: "kaplan_meier",
        x_axis: "followup_days",
        y_axis: "survival",
        color_series: "group_name",
        lower_bound: "ci_low",
        upper_bound: "ci_high",
      },
      data: {
        columns: [
          { key: "followup_days", label: "Follow-up days", data_type: "number" },
          { key: "survival", label: "Survival probability", data_type: "number" },
          { key: "group_name", label: "Group", data_type: "string" },
          { key: "ci_low", label: "CI low", data_type: "number" },
          { key: "ci_high", label: "CI high", data_type: "number" },
        ],
        rows: [
          { followup_days: 0, survival: 1, group_name: "A", ci_low: 1, ci_high: 1 },
          { followup_days: 10, survival: 0.9, group_name: "A", ci_low: 0.8, ci_high: 0.97 },
          { followup_days: 0, survival: 1, group_name: "B", ci_low: 1, ci_high: 1 },
          { followup_days: 10, survival: 0.8, group_name: "B", ci_low: 0.68, ci_high: 0.89 },
        ],
        row_count: 4,
        truncated: false,
      },
    });

    const mapped = mapAgentResultToAnalysis(payload, payload.question);

    expect(mapped.chartKind).toBe("KAPLAN_MEIER");
    expect(mapped.compatibleCharts).toEqual(["KAPLAN_MEIER"]);
    expect(mapped.chartLowerKey).toBe("ci_low");
    expect(mapped.chartUpperKey).toBe("ci_high");
  });

  it("maps forest estimates, bounds, null value, and log scale", () => {
    const payload = result({
      presentation: {
        type: "forest",
        x_axis: "hazard_ratio",
        y_axis: "subgroup",
        lower_bound: "ci_low",
        upper_bound: "ci_high",
        reference_value: 1,
        log_scale: true,
      },
      data: {
        columns: [
          { key: "hazard_ratio", label: "Hazard ratio", data_type: "number" },
          { key: "subgroup", label: "Subgroup", data_type: "string" },
          { key: "ci_low", label: "CI low", data_type: "number" },
          { key: "ci_high", label: "CI high", data_type: "number" },
        ],
        rows: [
          { hazard_ratio: 1.8, subgroup: "Older", ci_low: 1.2, ci_high: 2.6 },
          { hazard_ratio: 0.7, subgroup: "Younger", ci_low: 0.4, ci_high: 0.9 },
        ],
        row_count: 2,
        truncated: false,
      },
    });

    const mapped = mapAgentResultToAnalysis(payload, payload.question);

    expect(mapped.chartKind).toBe("FOREST");
    expect(mapped.compatibleCharts).toEqual(["FOREST"]);
    expect(mapped.chartReferenceValue).toBe(1);
    expect(mapped.chartLogScale).toBe(true);
  });
});

describe("scopeApplied", () => {
  const asked = { column: "patient_id", id: "P1" };
  it("accepts only an exact echo of the requested scope", () => {
    expect(scopeApplied(asked, { column: "patient_id", id: "P1" })).toBe(true);
    expect(scopeApplied(asked, undefined)).toBe(false); // older backend ignored the field
    expect(scopeApplied(asked, null)).toBe(false);
    expect(scopeApplied(asked, { column: "patient_id", id: "P2" })).toBe(false);
  });
});

describe("every chart the server sends is shown", () => {
  const payload = (values: number[], presentationType: "bar" | "pie" = "bar") =>
    result({
      presentation: { type: presentationType, x_axis: "sex", y_axis: "mean_age" },
      data: {
        columns: [
          { key: "sex", label: "Group", data_type: "string" },
          { key: "mean_age", label: "Rate", data_type: "number" },
        ],
        rows: values.map((v, i) => ({ sex: `g${i}`, mean_age: v })),
        row_count: values.length,
        truncated: false,
      },
    });

  it("keeps the chart for 100, 0, 0 as well as the table", () => {
    const mapped = mapAgentResultToAnalysis(payload([100, 0, 0]), "q");
    expect(mapped.compatibleCharts.length).toBeGreaterThan(0);
    expect(mapped.tableRows).toHaveLength(3);
  });

  it("still shows a chart that compares real values", () => {
    const mapped = mapAgentResultToAnalysis(payload([100, 40, 0, 15]), "q");
    expect(mapped.compatibleCharts.length).toBeGreaterThan(0);
  });

  it("shows several charts as tabs, the first one leading", () => {
    const base = payload([100, 40, 0, 15]);
    const mapped = mapAgentResultToAnalysis(
      {
        ...base,
        presentations: [
          { type: "bar", x_axis: "sex", y_axis: "mean_age", title: "First" },
          { type: "line", x_axis: "sex", y_axis: "mean_age", title: "Second" },
          { type: "pie", x_axis: "sex", y_axis: "mean_age", title: "Third" },
          { type: "area", x_axis: "sex", y_axis: "mean_age", title: "Fourth" },
        ],
      },
      "q",
    );
    expect(mapped.chartTitle).toBe("First");
    expect(mapped.chartViews).toHaveLength(4);
  });
});

describe("a general answer (no SQL)", () => {
  it("shows its text, keeps the not-checked label and draws no chart or table", () => {
    const payload = {
      status: "success",
      question: "Explain what that SQL does.",
      task_type: "both",
      answer: { type: "text", title: "Answer", summary: "It averages age for each sex.\n\nEach row is one ICU day." },
      data: null,
      presentation: { type: "text" },
      metadata: {
        sql: null,
        verified: false,
        cross_check: { status: "not_checked", category: "general_answer", reason: "Answered without running any SQL." },
      },
    } as unknown as FinalResultPayload;
    const mapped = mapAgentResultToAnalysis(payload, "Explain what that SQL does.");
    expect(mapped.interpretation).toContain("It averages age for each sex.");
    expect(mapped.crossCheck?.category).toBe("general_answer");
    expect(mapped.compatibleCharts).toEqual([]);
    expect(mapped.tableRows).toHaveLength(0);
    expect(canRate(mapped)).toBe(false);
  });
});

describe("several charts from the server", () => {
  it("shows each chart as its own tab in the kind it chose, with no other kinds to switch to", () => {
    const rows = ["a", "b", "c"].map((g, i) => ({ g, n: 5 + i * 3 }));
    const payload = result({
      data: {
        columns: [
          { key: "g", label: "G", data_type: "string" },
          { key: "n", label: "N", data_type: "number" },
        ],
        rows,
        row_count: rows.length,
        truncated: false,
      },
      presentations: ["bar", "horizontal_bar", "pie", "line"].map((type) => ({
        type: type as "bar",
        x_axis: "g",
        y_axis: "n",
        source: "inferred" as const,
      })),
    });
    const mapped = mapAgentResultToAnalysis(payload, payload.question);
    expect(mapped.chartViews).toHaveLength(4);
    const all = [mapped, ...(mapped.chartViews ?? [])];
    expect(all.every((v) => v.compatibleCharts.length === 1)).toBe(true);
    expect((mapped.chartViews ?? []).map((v) => v.chartKind)).toEqual(["BAR", "HORIZONTAL_BAR", "PIE", "LINE"]);
  });
});

describe("documentation answers", () => {
  it("maps the evidence and the docs label", () => {
    const mapped = mapAgentResultToAnalysis(
      {
        status: "success",
        question: "How is X derived?",
        answer: { type: "text", title: "From the dataset documentation", summary: "Running sum [1]." },
        metadata: { cross_check: { status: "not_checked", category: "docs_answer", reason: "r" } },
        evidence: [{ rank: 1, source_type: "notebook", source_name: "n.ipynb", section: "Vent", columns: "cum", excerpt: "code", cited: true }],
      } as never,
      "How is X derived?",
    );
    expect(mapped.crossCheck?.category).toBe("docs_answer");
    expect(mapped.evidence).toEqual([{ rank: 1, sourceType: "notebook", sourceName: "n.ipynb", section: "Vent", columns: "cum", excerpt: "code", cited: true }]);
  });
});
