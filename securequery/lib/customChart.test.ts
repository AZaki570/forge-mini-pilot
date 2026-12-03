import { describe, expect, it } from "vitest";
import { columnKinds, customRows, customView, type CustomSpec } from "./customChart";

const rows = [
  { sex: "F", unit: "MICU", patients: 5, los: 4.5 },
  { sex: "F", unit: "SICU", patients: 3, los: 6 },
  { sex: "M", unit: "MICU", patients: 7, los: 5 },
  { sex: "M", unit: "SICU", patients: 4, los: 7 },
];
const base: CustomSpec = { kind: "BAR", x: "sex", y: "patients", series: "", combine: "sum" };

describe("custom chart", () => {
  it("tells number columns from category columns", () => {
    expect(columnKinds(["sex", "patients"], rows)).toEqual({ sex: "text", patients: "number" });
  });
  it("combines repeated values with the chosen function", () => {
    expect(customRows(base, rows).rows).toEqual([{ sex: "F", patients: 8 }, { sex: "M", patients: 11 }]);
    expect(customRows({ ...base, y: "los", combine: "mean" }, rows).rows.map((r) => r.los)).toEqual([5.25, 6]);
    const counted = customRows({ ...base, combine: "count" }, rows);
    expect(counted.yKey).toBe("Rows");
    expect(counted.rows.map((r) => r.Rows)).toEqual([2, 2]);
  });
  it("splits into series and keeps raw rows for a scatter", () => {
    expect(customRows({ ...base, series: "unit" }, rows).rows).toHaveLength(4);
    const scatter = customRows({ ...base, kind: "SCATTER", x: "los", combine: "none" }, rows);
    expect(scatter.rows).toHaveLength(4);
  });
  it("builds a view that names the combination", () => {
    const built = customView({ ...base, series: "unit" }, rows, (k) => k)!;
    expect(built.view.chartKind).toBe("BAR");
    expect(built.view.chartSeriesKey).toBe("unit");
    expect(built.view.chartTitle).toBe("patients by sex and unit");
    expect(customView(base, [], (k) => k)).toBeNull();
  });
});

describe("allCombos", () => {
  it("lists every chart the table can be drawn as, leaving out only what cannot be drawn", async () => {
    const { allCombos, comboLabel } = await import("./customChart");
    const more = [...rows, ...rows.map((r) => ({ ...r, patients: r.patients + 1 }))].map((r) => ({ ...r, mortality_percent: 10 }));
    const cols = ["sex", "unit", "patients", "mortality_percent"];
    const kinds = columnKinds(cols, more);
    const combos = allCombos(cols, kinds, more);
    const has = (kind: string, x: string, y: string, series = "") => combos.some((c) => c.kind === kind && c.x === x && c.y === y && c.series === series);
    expect(has("BAR", "sex", "patients")).toBe(true);
    expect(has("STACKED_BAR", "sex", "patients", "unit")).toBe(true);
    expect(has("HEATMAP", "sex", "patients", "unit")).toBe(true);
    expect(has("PIE", "sex", "mortality_percent")).toBe(true);
    expect(has("LINE", "sex", "patients")).toBe(true);
    expect(has("SCATTER", "patients", "mortality_percent")).toBe(true);
    expect(has("BAR", "patients", "mortality_percent")).toBe(true); // a number with few values can go across
    const counted = combos.find((c) => c.combine === "count" && c.kind === "BAR" && c.x === "sex" && !c.series)!;
    expect(comboLabel(counted, (k) => k)).toBe("Number of rows by sex");
    expect(allCombos(cols, kinds, more.slice(0, 2)).some((c) => c.kind === "SCATTER")).toBe(false); // too few points
    expect(combos.length).toBeGreaterThan(60);
  });
});

describe("switching a chart's columns in place", () => {
  it("offers the other measures and categories and rewrites the title", async () => {
    const { chartChoices, swapColumns } = await import("./customChart");
    const panel = { chartKind: "BAR", compatibleCharts: ["BAR"], chartXKey: "sex", chartYKey: "patients", chartTitle: "old", chartDescription: "old" } as never;
    const choices = chartChoices(rows, panel);
    expect(choices.measures).toEqual(["patients", "los"]);
    expect(choices.across).toEqual(["sex", "unit"]);
    const swapped = swapColumns(panel, { y: "los" }, (k) => k);
    expect(swapped.chartYKey).toBe("los");
    expect(swapped.chartTitle).toBe("los by sex");
    expect(swapped.chartDescription).toBeUndefined();
    expect(swapColumns(panel, undefined, (k) => k)).toBe(panel);
    const scatter = { chartKind: "SCATTER", chartXKey: "patients", chartYKey: "los" } as never;
    expect(chartChoices(rows, scatter).across).toEqual(["patients", "los"]);
  });
});

describe("heatmap and stacked bar", () => {
  it("keep their series when every x value occurs once, and are not offered as a count of ones", async () => {
    const { buildEChartsOption } = await import("./echartsOptions");
    const { allCombos } = await import("./customChart");
    const unique = [{ unit: "A", sex: "F", n: 5 }, { unit: "B", sex: "M", n: 3 }, { unit: "C", sex: "F", n: 4 }];
    const option = buildEChartsOption({ chartData: unique, chartXKey: "unit", chartYKey: "n", chartSeriesKey: "sex", chartKind: "HEATMAP" } as never, "HEATMAP", {}) as { series: { type: string }[] };
    expect(option.series[0]!.type).toBe("heatmap");
    const combos = allCombos(["unit", "sex", "n"], { unit: "text", sex: "text", n: "number" }, unique as never);
    expect(combos.some((c) => c.combine === "count" && c.x === "unit")).toBe(false); // every unit has one row, so every count would be 1
    expect(combos.some((c) => c.kind === "STACKED_BAR" && c.x === "unit")).toBe(false); // unit never repeats, so a stack has one piece
    expect(combos.some((c) => c.kind === "HEATMAP")).toBe(true);
  });
});
