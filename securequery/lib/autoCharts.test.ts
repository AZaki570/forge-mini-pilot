import { describe, expect, it } from "vitest";
import { generateAutoCharts } from "./autoCharts";
import type { Dataset } from "./types";

function makeDataset(n = 120): Dataset {
  const rows = Array.from({ length: n }, (_, i) => {
    const sex = i % 2 === 0 ? "Female" : "Male";
    const unit = ["MICU", "SICU", "CCU"][i % 3]!;
    return {
      patient_id: `P${i}`,
      sex,
      unit,
      // Male patients are heavier by construction, so a clear group effect exists.
      weight: (sex === "Male" ? 90 : 65) + (i % 7),
      noise: (i * 37) % 11,
      // Deaths concentrate in the CCU unit.
      died: unit === "CCU" ? ((i * 13) % 10 < 8 ? 1 : 0) : (i * 13) % 10 === 0 ? 1 : 0,
      admit_date: `2025-${String(1 + (i % 6)).padStart(2, "0")}-${String(1 + (i % 27)).padStart(2, "0")}`,
    };
  });
  return {
    id: "t",
    name: "t",
    fileName: "t.csv",
    dictionaryFileName: "",
    dictionary: [],
    rows,
    mountedAt: "",
    columns: [
      { name: "patient_id", kind: "categorical" },
      { name: "sex", kind: "categorical" },
      { name: "unit", kind: "categorical" },
      { name: "weight", kind: "continuous" },
      { name: "noise", kind: "continuous" },
      { name: "died", kind: "continuous" },
      { name: "admit_date", kind: "categorical" },
    ],
  } as Dataset;
}

describe("generateAutoCharts", () => {
  it("builds comparison, rate and trend charts from column types", () => {
    const specs = generateAutoCharts(makeDataset());
    const kinds = new Set(specs.map((s) => s.kind));
    expect(kinds).toEqual(new Set(["rate", "group-comparison", "trend"]));
  });

  it("finds the planted effects and never uses ID columns", () => {
    const specs = generateAutoCharts(makeDataset());
    const cmp = specs.find((s) => s.kind === "group-comparison")!;
    expect(cmp.id).toContain("weight-sex");
    expect(cmp.takeaway).toContain("Male");
    const rate = specs.find((s) => s.kind === "rate")!;
    expect(rate.id).toBe("rate-died-unit");
    expect(rate.takeaway).toContain("CCU");
    expect(specs.some((s) => s.id.includes("patient_id"))).toBe(false);
  });

  it("mixes chart kinds at the front of the list", () => {
    const first = generateAutoCharts(makeDataset()).slice(0, 3).map((s) => s.kind);
    expect(new Set(first).size).toBe(3);
  });

  it("skips pairs where the outcome is just a restatement of the group", () => {
    const ds = makeDataset();
    // dest "Death" always has died=1, every other destination died=0.
    ds.rows = ds.rows.map((r, i) => ({ ...r, dest: i % 3 === 0 ? "Death" : "Home", died: i % 3 === 0 ? 1 : 0 }));
    ds.columns = [...ds.columns, { name: "dest", kind: "categorical" }];
    const specs = generateAutoCharts(ds);
    expect(specs.some((s) => s.id === "rate-died-dest")).toBe(false);
  });

  it("returns nothing for tiny datasets", () => {
    expect(generateAutoCharts(makeDataset(10))).toEqual([]);
  });
});

function makeRichDataset(n = 240): Dataset {
  const rows = Array.from({ length: n }, (_, i) => {
    const sex = i % 2 === 0 ? "Female" : "Male";
    const unit = ["MICU", "SICU", "CCU"][i % 3]!;
    const age = 20 + ((i * 7) % 70);
    return {
      patient_id: `P${i}`,
      sex,
      unit,
      // Diagnosis depends on sex so the two categories are associated.
      dx: sex === "Male" ? (i % 5 < 4 ? "Cardiac" : "Sepsis") : i % 5 < 1 ? "Cardiac" : "Sepsis",
      age_years: age,
      // Risk rises with age.
      died: ((i * 13) % 100) < age - 15 ? 1 : 0,
      icu_day: (i % 10) + 1,
      lactate: ((i % 10) + 1) * 2 + ((i * 3) % 4),
      // Lab is never recorded in CCU.
      lab: unit === "CCU" ? "" : 5 + ((i * 11) % 9),
    };
  });
  return {
    id: "rich",
    name: "rich",
    fileName: "rich.csv",
    dictionaryFileName: "",
    dictionary: [],
    rows,
    mountedAt: "",
    columns: [
      { name: "patient_id", kind: "categorical" },
      { name: "sex", kind: "categorical" },
      { name: "unit", kind: "categorical" },
      { name: "dx", kind: "categorical" },
      { name: "age_years", kind: "continuous" },
      { name: "died", kind: "continuous" },
      { name: "icu_day", kind: "continuous" },
      { name: "lactate", kind: "continuous" },
      { name: "lab", kind: "continuous" },
    ],
  } as Dataset;
}

describe("generateAutoCharts, extra chart types", () => {
  const specs = generateAutoCharts(makeRichDataset());

  it("finds an association between two categories and stacks it to 100%", () => {
    const mix = specs.find((s) => s.kind === "composition");
    expect(mix).toBeDefined();
    expect(mix!.id).toMatch(/mix-(sex-dx|dx-sex)/);
    expect(mix!.takeaway).toMatch(/Cardiac|Sepsis/);
  });

  it("shows outcome rate by age band when an age column exists", () => {
    const age = specs.find((s) => s.kind === "age-band");
    expect(age?.id).toBe("age-died");
    expect(age!.takeaway).toContain("ages");
  });

  it("tracks the measure that drifts across day of stay", () => {
    const day = specs.find((s) => s.kind === "by-day");
    expect(day?.id).toBe("day-lactate");
    expect(day!.takeaway).toContain("up");
  });

  it("flags missingness that clusters in one group", () => {
    const miss = specs.find((s) => s.kind === "missing-pattern");
    expect(miss?.id).toBe("miss-lab-unit");
    expect(miss!.takeaway).toContain("CCU");
  });

  it("does not slice by one column more than twice", () => {
    const uses = new Map<string, number>();
    for (const s of specs) if (s.group) uses.set(s.group, (uses.get(s.group) ?? 0) + 1);
    expect(Math.max(...uses.values())).toBeLessThanOrEqual(2);
  });
});
