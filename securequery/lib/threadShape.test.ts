import { describe, expect, it } from "vitest";
import { restoreThread, THREAD_VERSION } from "@/lib/threadShape";

const kpi = { label: "x", value: "1", hint: "" };
const msg = {
  id: "m1",
  question: "q",
  headline: "h",
  interpretation: "i",
  kpis: [kpi, kpi, kpi, kpi],
  chartKind: "BAR",
  chartData: [],
  chartXKey: "a",
  chartYKey: "b",
  tableColumns: [],
  tableRows: [],
  sql: "SELECT 1",
  methodology: { testName: "t", testStatistic: "", degreesOfFreedom: "", variableRoles: "" },
  compatibleCharts: ["BAR"],
};

describe("restoreThread", () => {
  it("restores a valid versioned conversation", () => {
    expect(restoreThread({ v: THREAD_VERSION, thread: [msg] })).toHaveLength(1);
  });
  it("drops the whole conversation when one entry is missing fields the view reads", () => {
    const { compatibleCharts: _omit, ...broken } = msg;
    void _omit;
    expect(restoreThread({ v: THREAD_VERSION, thread: [msg, broken] })).toBeNull();
  });
  it("drops an older or unversioned save", () => {
    expect(restoreThread({ v: 0, thread: [msg] })).toBeNull();
    expect(restoreThread([msg])).toBeNull();
    expect(restoreThread(null)).toBeNull();
  });
});
