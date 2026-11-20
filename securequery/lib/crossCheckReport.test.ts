import { describe, expect, it } from "vitest";
import { describeMethod, reasonForReport } from "@/lib/crossCheckReport";
import type { CrossCheckResult } from "@/lib/types";

const cross: CrossCheckResult = {
  status: "disagreed",
  reason: "Two independent checks got different results.",
  rounds: 3,
  category: "values",
  explanation: "Both methods ran but their results did not match.",
  methods: [
    { name: "SQL agent", kind: "sql_agent", outcome: "answered", detail: null, unit: "patients", shape: "single value", rows: 1, columns_used: ["mechanical_ventilation"], assumptions: [], code: "SELECT 1" },
    { name: "Independent pandas check", kind: "pandas_check", outcome: "failed", detail: "code crashed", unit: null, shape: null, rows: null, columns_used: [], assumptions: [], code: null },
  ],
};

describe("reasonForReport", () => {
  it("summarises the category, explanation and each method", () => {
    const text = reasonForReport(cross)!;
    expect(text).toContain("[values]");
    expect(text).toContain("SQL agent: answered.");
    expect(text).toContain("Independent pandas check: failed (code crashed).");
  });
  it("never exceeds the data-team limit", () => {
    expect(reasonForReport({ ...cross, explanation: "x".repeat(900) })!.length).toBeLessThanOrEqual(500);
  });
  it("falls back to the plain reason for older backends", () => {
    expect(reasonForReport({ status: "disagreed", reason: "Plain reason.", rounds: 3 })).toContain("Plain reason.");
    expect(reasonForReport(null)).toBeNull();
  });
});

describe("describeMethod", () => {
  it("lists what an answering method did, and why a failed one failed", () => {
    expect(describeMethod(cross.methods![0]!)).toEqual(["counted patients", "returned a single value", "used mechanical_ventilation"]);
    expect(describeMethod(cross.methods![1]!)).toEqual(["code crashed"]);
  });
});
