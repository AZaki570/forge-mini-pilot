import { describe, expect, it } from "vitest";
import { HISTORY_LIMIT, pushHistory, rowsToCsv, sandboxChartResult, type HistoryEntry, type SandboxRun } from "./sandbox";

const run = (over: Partial<SandboxRun>): SandboxRun => ({
  status: "success",
  columns: ["sex", "n"],
  rows: [
    { sex: "F", n: 10 },
    { sex: "M", n: 12 },
  ],
  row_count: 2,
  truncated: false,
  elapsed_ms: 5,
  ...over,
});

describe("sandboxChartResult", () => {
  it("charts label + measure from the data", () => {
    const r = sandboxChartResult("SELECT 1", run({}))!;
    expect(r.chartXKey).toBe("sex");
    expect(r.chartYKey).toBe("n");
    expect(r.compatibleCharts.length).toBeGreaterThan(0);
  });

  it("does not chart truncated, scalar or error results", () => {
    expect(sandboxChartResult("x", run({ truncated: true }))).toBeNull();
    expect(sandboxChartResult("x", run({ columns: ["n"], rows: [{ n: 1 }, { n: 2 }] }))).toBeNull();
    expect(sandboxChartResult("x", run({ status: "error" }))).toBeNull();
    expect(sandboxChartResult("x", run({ rows: [{ sex: "F", n: 1 }] }))).toBeNull();
  });

  it("refuses raw rows with repeated x (would be silently aggregated)", () => {
    const raw = run({
      columns: ["patient_id", "visit", "age"],
      rows: [
        { patient_id: "P1", visit: "V1", age: 40 },
        { patient_id: "P1", visit: "V2", age: 40 },
        { patient_id: "P2", visit: "V3", age: 55 },
      ],
    });
    expect(sandboxChartResult("x", raw)).toBeNull();
  });

  it("drops a high-cardinality series column", () => {
    const rows = Array.from({ length: 20 }, (_, i) => ({ g: `g${i}`, id: `id${i}`, n: i }));
    const r = sandboxChartResult("x", run({ columns: ["g", "id", "n"], rows }))!;
    expect(r.chartSeriesKey).toBeUndefined();
  });

  it("needs a numeric measure", () => {
    const text = run({ columns: ["a", "b"], rows: [{ a: "x", b: "y" }, { a: "z", b: "w" }] });
    expect(sandboxChartResult("x", text)).toBeNull();
  });

  it("uses a second label column as series", () => {
    const r = sandboxChartResult(
      "x",
      run({
        columns: ["year", "sex", "n"],
        rows: [
          { year: "2020", sex: "F", n: 1 },
          { year: "2020", sex: "M", n: 2 },
          { year: "2021", sex: "F", n: 3 },
          { year: "2021", sex: "M", n: 4 },
        ],
      }),
    )!;
    expect(r.chartSeriesKey).toBe("sex");
  });
});

describe("rowsToCsv", () => {
  it("quotes and neutralises formulas", () => {
    const csv = rowsToCsv(
      ["a", "b"],
      [
        { a: 'He said "hi", ok', b: "=SUM(A1)" },
        { a: null, b: -3 },
      ],
    );
    expect(csv).toBe('a,b\r\n"He said ""hi"", ok",\'=SUM(A1)\r\n,-3');
  });
});

describe("pushHistory", () => {
  const entry = (sql: string, id = sql): HistoryEntry => ({
    id,
    sql,
    ranAt: "2026-01-01",
    status: "success",
    rowCount: 1,
    elapsedMs: 1,
  });
  it("puts newest first and dedupes identical SQL", () => {
    const h = pushHistory(pushHistory([], entry("a")), entry("b"));
    expect(pushHistory(h, entry("a ", "a2")).map((x) => x.id)).toEqual(["a2", "b"]);
  });
  it("caps length", () => {
    let h: HistoryEntry[] = [];
    for (let i = 0; i < HISTORY_LIMIT + 10; i++) h = pushHistory(h, entry(`q${i}`));
    expect(h).toHaveLength(HISTORY_LIMIT);
  });
});

import { primarySqlFromResult } from "./sandbox";
describe("primarySqlFromResult", () => {
  it("drops headers and the chart query", () => {
    expect(
      primarySqlFromResult("-- Answer query\nSELECT 1 FROM patients\n\n-- Chart data query\nSELECT 2 FROM patients"),
    ).toBe("SELECT 1 FROM patients");
    expect(primarySqlFromResult("SELECT 3")).toBe("SELECT 3");
  });
});
