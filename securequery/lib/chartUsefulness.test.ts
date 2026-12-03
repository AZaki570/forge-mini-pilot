import { describe, expect, it } from "vitest";
import { chartCarriesInformation, usefulCharts } from "./chartUsefulness";
import type { ChartKind, ChartViewSpec } from "./types";

const view = (chartKind: ChartKind, extra: Partial<ChartViewSpec> = {}): ChartViewSpec => ({
  chartKind,
  compatibleCharts: [chartKind],
  chartXKey: "group",
  chartYKey: "rate",
  ...extra,
});
const rows = (values: number[]) => values.map((rate, i) => ({ group: `g${i}`, rate }));

describe("chartCarriesInformation", () => {
  it("rejects a chart with no rows, one point or two points", () => {
    expect(chartCarriesInformation([], view("BAR"))).toBe(false);
    expect(chartCarriesInformation(rows([40]), view("BAR"))).toBe(false);
    expect(chartCarriesInformation(rows([40, 55]), view("LINE"))).toBe(false);
  });
  it("rejects a chart where one value fills most of the points, like 100, 0, 0", () => {
    expect(chartCarriesInformation(rows([100, 0, 0]), view("BAR"))).toBe(false);
    expect(chartCarriesInformation(rows([0, 0, 0]), view("BAR"))).toBe(false);
    expect(chartCarriesInformation(rows([50, 50, 50, 50]), view("HORIZONTAL_BAR"))).toBe(false);
    expect(chartCarriesInformation(rows([5, 5, 9]), view("LINE"))).toBe(false);
    expect(chartCarriesInformation(rows([0, 0, 0, 0, 0, 12]), view("BAR"))).toBe(false);
  });
  it("keeps a chart that really compares values", () => {
    expect(chartCarriesInformation(rows([100, 20, 0]), view("BAR"))).toBe(true);
    expect(chartCarriesInformation(rows([10, 20, 30]), view("LINE"))).toBe(true);
    expect(chartCarriesInformation(rows([1, 2, 3, 3]), view("BAR"))).toBe(true);
    expect(chartCarriesInformation(rows([0, 0, 4, 7, 9, 12]), view("BAR"))).toBe(true);
  });
  it("ignores values that are not numbers", () => {
    const text = [{ group: "a", rate: "n/a" }, { group: "b", rate: null }, { group: "c", rate: 3 }];
    expect(chartCarriesInformation(text, view("BAR"))).toBe(false);
    const numbers = [{ group: "a", rate: "4.5" }, { group: "b", rate: 6 }, { group: "c", rate: 9 }];
    expect(chartCarriesInformation(numbers, view("BAR"))).toBe(true);
  });
  it("needs three different positive slices for a pie", () => {
    expect(chartCarriesInformation(rows([10, 0, 0]), view("PIE"))).toBe(false);
    expect(chartCarriesInformation(rows([1, 1, 1]), view("PIE"))).toBe(false);
    expect(chartCarriesInformation(rows([10, 5]), view("PIE"))).toBe(false);
    expect(chartCarriesInformation(rows([10, 5, 3]), view("PIE"))).toBe(true);
  });
  it("needs three varied points for a scatter", () => {
    const v = view("SCATTER", { chartXKey: "x", chartYKey: "y" });
    expect(chartCarriesInformation([{ x: 1, y: 2 }, { x: 2, y: 3 }], v)).toBe(false);
    expect(chartCarriesInformation([{ x: 1, y: 2 }, { x: 1, y: 3 }, { x: 1, y: 4 }], v)).toBe(false);
    expect(chartCarriesInformation([{ x: 1, y: 2 }, { x: 2, y: 3 }, { x: 3, y: 5 }], v)).toBe(true);
  });
  it("keeps a forest plot with an estimate and a survival curve with two points", () => {
    expect(chartCarriesInformation([{ group: "a", rate: 1.2 }], view("FOREST", { chartXKey: "rate" }))).toBe(true);
    expect(chartCarriesInformation(rows([1]), view("KAPLAN_MEIER"))).toBe(false);
    expect(chartCarriesInformation(rows([1, 0.8]), view("KAPLAN_MEIER"))).toBe(true);
  });
});

describe("usefulCharts", () => {
  it("drops the empty charts and keeps the rest in order", () => {
    const data = rows([5, 9, 2, 7]);
    const kept = usefulCharts(data, [view("PIE", { chartTitle: "keep 1" }), view("BAR", { chartYKey: "missing", chartTitle: "drop" }), view("LINE", { chartTitle: "keep 2" })]);
    expect(kept.map((v) => v.chartTitle)).toEqual(["keep 1", "keep 2"]);
  });
});
