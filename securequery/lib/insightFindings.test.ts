import { describe, expect, it } from "vitest";
import { buildFindings } from "./insightFindings";
import type { DatasetInsightBundle } from "./datasetInsights";

function bundle(over: Partial<DatasetInsightBundle> = {}): DatasetInsightBundle {
  return {
    overview: { rowCount: 400, columnCount: 5, continuousCount: 3, categoricalCount: 2, completenessPct: 100, dictionaryEntries: 5 },
    missingness: [],
    typeMix: [],
    domains: [],
    continuousSummaries: [],
    categoricalBreakdowns: [],
    topCorrelations: [],
    spotlightKpis: [],
    ...over,
  };
}

describe("buildFindings", () => {
  it("flags heavily missing variables first", () => {
    const f = buildFindings(
      bundle({
        overview: { rowCount: 400, columnCount: 5, continuousCount: 3, categoricalCount: 2, completenessPct: 90, dictionaryEntries: 5 },
        missingness: [{ variable: "lactate", missing: 160, missingPct: 40, present: 240 }],
        topCorrelations: [{ varA: "a", varB: "b", r: 0.9 }],
      }),
    );
    expect(f[0]).toMatchObject({ id: "heavy-missing", tone: "attention", section: "quality" });
    expect(f[0]!.text).toContain("lactate (40%)");
    expect(f.some((x) => x.id === "top-correlation")).toBe(true);
  });

  it("describes direction of the strongest correlation and skips weak ones", () => {
    const neg = buildFindings(bundle({ topCorrelations: [{ varA: "x", varB: "y", r: -0.7 }] }));
    expect(neg.find((x) => x.id === "top-correlation")!.text).toContain("opposite directions");
    const weak = buildFindings(bundle({ topCorrelations: [{ varA: "x", varB: "y", r: 0.2 }] }));
    expect(weak.find((x) => x.id === "top-correlation")).toBeUndefined();
  });

  it("warns on tiny cohorts and dominant categories", () => {
    const f = buildFindings(
      bundle({
        overview: { rowCount: 12, columnCount: 2, continuousCount: 1, categoricalCount: 1, completenessPct: 100, dictionaryEntries: 2 },
        categoricalBreakdowns: [{ variable: "sex", label: "sex", total: 12, categories: [{ value: "F", count: 11, pct: 91.7 }, { value: "M", count: 1, pct: 8.3 }] }],
      }),
    );
    expect(f.map((x) => x.id)).toEqual(expect.arrayContaining(["small-n", "dominant-category"]));
  });
});
