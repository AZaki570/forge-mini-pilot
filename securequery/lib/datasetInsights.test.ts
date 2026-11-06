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
