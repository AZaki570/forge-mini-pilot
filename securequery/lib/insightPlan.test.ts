import { describe, expect, it } from "vitest";
import { parseCsvText } from "./csv";
import { computeDatasetInsights } from "./datasetInsights";
import { buildInsightPlan, describeGrain, planFindings } from "./insightPlan";
import { cached, isCached, isHeavy } from "./heavyCompute";

function ds(csv: string) {
  return parseCsvText(csv, "t.csv");
}

function daily() {
  const lines = ["patient_id,day,icu_death,sepsis,age,lactate,unit,site"];
  for (let p = 0; p < 20; p++) {
    for (let d = 0; d < 5; d++) {
      lines.push(`P${p},${d},${p === 0 ? 1 : 0},${p % 2},${40 + p},${1 + ((p * d) % 7)},ICU${p % 3},A`);
    }
  }
  return ds(lines.join("\n"));
}

describe("describeGrain", () => {
  it("recognises repeated rows per patient", () => {
    const g = describeGrain(daily());
    expect(g).toMatchObject({ rows: 100, entities: 20, repeated: true, entityPlural: "patients", unit: "ICU days" });
    expect(g.sentence).toContain("20 patients");
  });

  it("falls back to records without an id column", () => {
    const g = describeGrain(ds("a,b\n1,2\n3,4\n5,6"));
    expect(g).toMatchObject({ idColumn: null, unit: "records", repeated: false });
  });

  it("names one-row-per-entity data by its entity", () => {
    const g = describeGrain(ds("customer_id,spend\nc1,5\nc2,6\nc3,7"));
    expect(g).toMatchObject({ repeated: false, unit: "customers" });
  });
});

describe("buildInsightPlan", () => {
  it("separates yes/no flags, drops constants and ranks the rest", () => {
    const d = daily();
    const insights = computeDatasetInsights(d);
    const plan = buildInsightPlan(d, insights, false);
    expect(plan.flags.map((f) => f.variable).sort()).toEqual(["icu_death", "sepsis"]);
    expect(plan.distributions.map((c) => c.variable)).not.toContain("icu_death");
    expect(plan.categories.map((c) => c.variable)).not.toContain("site"); // one value only
    expect(plan.constants).toContain("site");
    expect(plan.sections).toContain("flags");
    expect(plan.sections).not.toContain("patterns");
    const f = planFindings(plan, insights);
    expect(f.map((x) => x.id)).toEqual(expect.arrayContaining(["repeated-rows", "constant-columns"]));
  });

  it("leads with data quality only when there are problems", () => {
    const d = daily();
    const clean = buildInsightPlan(d, computeDatasetInsights(d), true);
    expect(clean.leadWithQuality).toBe(false);
    expect(clean.sections[0]).toBe("patterns");

    const gappy = ds(
      ["id,x,y", ...Array.from({ length: 40 }, (_, i) => `${i},${i % 3 === 0 ? "" : i},${i}`)].join("\n"),
    );
    const plan = buildInsightPlan(gappy, computeDatasetInsights(gappy), false);
    expect(plan.sections[0]).toBe("quality");
  });

  it("omits sections that have nothing to show", () => {
    const d = ds(["a,b", ...Array.from({ length: 12 }, (_, i) => `x${i % 2},y${i % 3}`)].join("\n"));
    const plan = buildInsightPlan(d, computeDatasetInsights(d), false);
    expect(plan.sections).not.toContain("distributions");
    expect(plan.sections).not.toContain("relationships");
    expect(plan.sections).toContain("categories");
  });
});

describe("cached", () => {
  it("computes once per subject", () => {
    const s = {};
    let calls = 0;
    expect(cached("x", s, () => ++calls)).toBe(1);
    expect(cached("x", s, () => ++calls)).toBe(1);
    expect(isCached("x", s)).toBe(true);
    expect(isCached("x", {})).toBe(false);
  });

  it("treats only large datasets as heavy", () => {
    expect(isHeavy(daily())).toBe(false);
  });
});
