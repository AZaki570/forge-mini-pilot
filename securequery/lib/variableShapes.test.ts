import { describe, expect, it } from "vitest";
import { detectVariableShape } from "./variableShapes";
import type { Dataset } from "./types";

function ds(values: (string | number)[]): Dataset {
  return {
    id: "d",
    name: "d",
    fileName: "d.csv",
    dictionaryFileName: "d.csv",
    dictionary: [],
    rows: values.map((v) => ({ x: v })),
    columns: [{ name: "x", kind: "categorical" }] as Dataset["columns"],
    mountedAt: "",
  };
}

describe("detectVariableShape", () => {
  it("detects binary flags and orders larger group first", () => {
    const s = detectVariableShape(ds([0, 0, 0, 1, 1, ""]), "x");
    expect(s?.shape).toBe("binary");
    if (s?.shape !== "binary") return;
    expect(s.groups[0]).toMatchObject({ raw: "0", label: "No (0)", count: 3 });
    expect(s.groups[1]!.pct).toBeCloseTo(40);
    expect(s.missing).toBe(1);
  });

  it("detects ISO dates, bins by week and fills gaps", () => {
    const vals = ["2024-01-01", "2024-01-02", "2024-02-20", "2024-02-21"];
    const s = detectVariableShape(ds(vals), "x");
    expect(s?.shape).toBe("date");
    if (s?.shape !== "date") return;
    expect(s.unit).toBe("week");
    expect(s.spanDays).toBe(51);
    expect(s.bins.reduce((a, b) => a + b.count, 0)).toBe(4);
    expect(s.bins.some((b) => b.count === 0)).toBe(true);
  });

  it("ignores three-way categories and plain text", () => {
    expect(detectVariableShape(ds(["a", "b", "c", "a"]), "x")).toBeNull();
    expect(detectVariableShape(ds([1, 2, 3, 4]), "x")).toBeNull();
  });
});
