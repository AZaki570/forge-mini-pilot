import { describe, expect, it } from "vitest";
import { chooseSummaryView, SUMMARY_MAX_ROWS } from "./summaryView";

const heat = ["group", "a", "b", "c", "d", "e"];

describe("chooseSummaryView", () => {
  it("gives metric tiles for a single row with several columns, and nothing for one value", () => {
    const view = chooseSummaryView(["patients", "mortality_rate"], [{ patients: 40, mortality_rate: 12.5 }]);
    expect(view).toEqual({ kind: "tiles", tiles: [{ label: "Patients", value: "40" }, { label: "Mortality rate", value: "12.5" }] });
    expect(chooseSummaryView(["n"], [{ n: 3 }])).toBeNull();
  });

  it("draws bars per measure, each on its own scale, from zero", () => {
    const view = chooseSummaryView(
      ["site", "patients", "rate"],
      [
        { site: "A", patients: 10, rate: 0.5 },
        { site: "B", patients: 20, rate: 1 },
      ],
    );
    expect(view?.kind).toBe("bars");
    if (view?.kind !== "bars") return;
    expect(view.measures.map((m) => m.label)).toEqual(["Patients", "Rate"]);
    expect(view.measures[0].rows.map((r) => r.share)).toEqual([0.5, 1]);
    expect(view.measures[1].rows.map((r) => r.share)).toEqual([0.5, 1]);
  });

  it("leaves bars out when a measure's values are all equal or any is negative", () => {
    const view = chooseSummaryView(
      ["g", "same", "signed"],
      [
        { g: "x", same: 5, signed: -1 },
        { g: "y", same: 5, signed: 3 },
      ],
    );
    if (view?.kind !== "bars") throw new Error("expected bars");
    expect(view.measures[0].rows.every((r) => r.share === undefined)).toBe(true);
    expect(view.measures[1].rows.every((r) => r.share === undefined)).toBe(true);
    expect(view.measures[0].rows[0].value).toBe("5");
  });

  it("uses a heat-table for several measures and tints only where the column varies", () => {
    const rows = [
      { group: "g1", a: 1, b: 5, c: 1, d: 2, e: 9 },
      { group: "g2", a: 3, b: 5, c: 2, d: 4, e: 1 },
    ];
    const view = chooseSummaryView(heat, rows);
    expect(view?.kind).toBe("heat");
    if (view?.kind !== "heat") return;
    expect(view.headers).toEqual(["A", "B", "C", "D", "E"]);
    expect(view.rows[0].cells.map((c) => c.tint)).toEqual([0, 0, 0, 0, 1]);
    expect(view.rows[1].cells.map((c) => c.tint)).toEqual([1, 0, 1, 1, 0]);
    expect(view.rows[0].cells[4].value).toBe("9");
  });

  it("cuts long tables at 12 rows and says how many there are", () => {
    const rows = Array.from({ length: 30 }, (_, i) => ({ g: `g${i}`, v: i + 1 }));
    const view = chooseSummaryView(["g", "v"], rows);
    if (view?.kind !== "bars") throw new Error("expected bars");
    expect(view.measures[0].rows).toHaveLength(SUMMARY_MAX_ROWS);
    expect([view.shown, view.total]).toEqual([12, 30]);
  });

  it("gives nothing for empty, text-only or label-less numeric tables", () => {
    expect(chooseSummaryView([], [])).toBeNull();
    expect(chooseSummaryView(["a", "b"], [{ a: "x", b: "y" }, { a: "p", b: "q" }])).toBeNull();
    expect(chooseSummaryView(["a", "b"], [{ a: 1.5, b: 2 }, { a: 1.5, b: 3 }])).toBeNull();
  });

  it("uses a first column of distinct whole numbers (a day) as the row label", () => {
    const view = chooseSummaryView(["icu_day", "mean_map"], [{ icu_day: 1, mean_map: 70 }, { icu_day: 2, mean_map: 74 }]);
    expect(view?.kind).toBe("bars");
  });
});
