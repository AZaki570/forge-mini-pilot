import { describe, expect, it } from "vitest";
import {
  buildHistogram,
  computeDatasetInsights,
} from "./datasetInsights";
import type { Dataset } from "./types";

function miniDataset(): Dataset {
  return {
    id: "test",
    name: "Test",
    fileName: "test.csv",
    dictionaryFileName: "dict.csv",
    dictionary: [
      {
        variable: "age",
        label: "Age",
        cdiscDomain: "DM",
        terminology: "LOINC",
        unit: "years",
        referenceRange: "0-100",
        collectionMethod: "eCRF",
        validationRule: "required",
        kind: "continuous",
      },
      {
        variable: "sex",
        label: "Sex",
        cdiscDomain: "DM",
        terminology: "SNOMED",
        unit: "—",
        referenceRange: "M/F",
        collectionMethod: "eCRF",
        validationRule: "required",
        kind: "categorical",
      },
    ],
    mountedAt: new Date().toISOString(),
    columns: [
      { name: "age", kind: "continuous" },
      { name: "sex", kind: "categorical" },
    ],
    rows: [
      { age: 40, sex: "M" },
      { age: 50, sex: "F" },
      { age: 60, sex: "F" },
      { age: "", sex: "M" },
    ],
  };
}

describe("buildHistogram", () => {
  it("counts all values in bins", () => {
    const bins = buildHistogram([1, 2, 3, 4, 5, 6, 7, 8], 4);
    const total = bins.reduce((a, b) => a + b.count, 0);
    expect(total).toBe(8);
  });

  it("handles constant input", () => {
    expect(buildHistogram([5, 5, 5])).toEqual([{ bin: "5.0", count: 3 }]);
  });
});

describe("computeDatasetInsights", () => {
  it("computes row and column overview", () => {
    const insights = computeDatasetInsights(miniDataset());
    expect(insights.overview.rowCount).toBe(4);
    expect(insights.overview.columnCount).toBe(2);
    expect(insights.overview.continuousCount).toBe(1);
    expect(insights.overview.categoricalCount).toBe(1);
  });

  it("tracks missingness on age", () => {
    const insights = computeDatasetInsights(miniDataset());
    const ageMissing = insights.missingness.find((m) => m.variable === "age");
    expect(ageMissing?.missing).toBe(1);
    expect(ageMissing?.missingPct).toBe(25);
  });

  it("completeness reflects empty cells", () => {
    const insights = computeDatasetInsights(miniDataset());
    // 8 cells total, 1 missing -> 87.5%
    expect(insights.overview.completenessPct).toBeCloseTo(87.5, 1);
  });

  it("includes sex in categorical breakdown", () => {
    const insights = computeDatasetInsights(miniDataset());
    expect(insights.categoricalBreakdowns.some((c) => c.variable === "sex")).toBe(
      true,
    );
  });

  it("maps CDISC domain from dictionary", () => {
    const insights = computeDatasetInsights(miniDataset());
    expect(insights.domains.some((d) => d.domain === "DM")).toBe(true);
  });
});

describe("large inputs", () => {
  it("builds a histogram of a very large array without overflowing the stack", () => {
    const values = new Float64Array(1_000_000).map((_, i) => i % 100);
    const bins = buildHistogram(values);
    expect(bins.reduce((n, b) => n + b.count, 0)).toBe(1_000_000);
  });

  it("puts the maximum in the last bin and the minimum in the first", () => {
    const bins = buildHistogram([0, 1, 2, 3, 4, 5, 6, 7, 8]);
    expect(bins).toHaveLength(8);
    expect(bins[0]!.count).toBeGreaterThan(0);
    expect(bins[7]!.count).toBeGreaterThan(0);
    expect(bins.reduce((n, b) => n + b.count, 0)).toBe(9);
  });

  it("does not count blanks as zero in correlations", () => {
    const rows = Array.from({ length: 40 }, (_, i) => ({
      a: i % 2 === 0 ? i : "",
      b: i % 2 === 0 ? i * 2 : 1000, // the blank rows would wreck r if "" were read as 0
    }));
    const ds = {
      ...miniDataset(),
      columns: [
        { name: "a", kind: "continuous" },
        { name: "b", kind: "continuous" },
      ],
      dictionary: [],
      rows,
    } as unknown as Dataset;
    const pair = computeDatasetInsights(ds).topCorrelations.find((p) => p.varA === "a" && p.varB === "b");
    expect(pair?.r).toBeCloseTo(1, 6);
  });
});
