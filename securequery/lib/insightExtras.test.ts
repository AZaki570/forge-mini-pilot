import { describe, expect, it } from "vitest";
import { parseCsvText } from "./csv";
import { computeDatasetInsights } from "./datasetInsights";
import { computeInsightExtras } from "./insightExtras";
import { buildInsightPlan, orderSections } from "./insightPlan";

function run(csv: string) {
  const d = parseCsvText(csv, "t.csv");
  const insights = computeDatasetInsights(d);
  const plan = buildInsightPlan(d, insights, false);
  const extras = computeInsightExtras(d, insights, plan);
  return { d, insights, plan, extras };
}

function icu() {
  const lines = ["patient_id,day,date,icu_death,sex,age,lactate,note,site"];
  for (let p = 0; p < 60; p++) {
    for (let d = 0; d < 4; d++) {
      const dead = p % 5 === 0 ? 1 : 0;
      const lactate = dead ? 6 + d : 1 + d * 0.1;
      lines.push(
        `P${p},${d},2024-01-${String(d + 1).padStart(2, "0")},${dead},${p % 2 ? "F" : "M"},${40 + (p % 30)},${lactate},${d === 0 ? "unknown" : d},A`,
      );
    }
  }
  lines.push(lines[1]!); // an exact duplicate row
  return run(lines.join("\n"));
}

describe("computeInsightExtras", () => {
  it("finds the group that separates a measurement", () => {
    const { extras } = icu();
    const top = extras.groupEffects[0]!;
    expect(top.group).toBe("icu_death");
    expect(top.measure).toBe("lactate");
    expect(top.eta2).toBeGreaterThan(0.5);
    const yes = top.levels.find((l) => l.level === "yes")!;
    const no = top.levels.find((l) => l.level === "no")!;
    expect(yes.mean).toBeGreaterThan(no.mean);
  });

  it("counts duplicates, date range and constants", () => {
    const { extras } = icu();
    expect(extras.duplicates.count).toBe(1);
    expect(extras.dateRange).toMatchObject({ from: "2024-01-01", to: "2024-01-04", days: 4 });
    expect(extras.checks.map((c) => c.id)).toEqual(expect.arrayContaining(["duplicates", "one-value"]));
  });

  it("separates fixed attributes from repeated measures", () => {
    const { extras } = icu();
    const v = new Map(extras.variation.map((r) => [r.variable, r.changingPct]));
    expect(v.get("sex")).toBe(0);
    expect(v.get("lactate")).toBeGreaterThan(90);
    expect(extras.entityRows).toMatchObject({ min: 4, max: 5 });
  });

  it("flags a numeric column that also holds words", () => {
    const { extras } = icu();
    expect(extras.profile.find((p) => p.name === "note")!.tags).toContain("numbers mixed with text");
  });

  it("detects inconsistent labels and outliers", () => {
    const rows = ["g,x"];
    for (let i = 0; i < 60; i++) rows.push(`${i % 2 ? "Yes" : "yes "},${i === 5 ? 500 : 10 + (i % 7)}`);
    const { extras } = run(rows.join("\n"));
    expect(extras.checks.map((c) => c.id)).toContain("labels");
    expect(extras.outliers[0]).toMatchObject({ variable: "x" });
  });

  it("only adds sections the dataset supports", () => {
    const flat = run(["a,b", ...Array.from({ length: 40 }, (_, i) => `${i},${i * 2}`)].join("\n"));
    const sections = orderSections(flat.plan, flat.insights, flat.extras, false);
    expect(sections).not.toContain("structure");
    expect(sections).not.toContain("groups");
    expect(sections).toContain("profile");

    const { plan, insights, extras } = icu();
    const full = orderSections(plan, insights, extras, true);
    expect(full).toEqual(expect.arrayContaining(["structure", "groups", "checks", "unusual"]));
  });
});
