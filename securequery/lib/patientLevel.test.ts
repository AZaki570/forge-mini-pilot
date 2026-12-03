import { describe, expect, it } from "vitest";
import { parseCsvText } from "./csv";
import { getInsightPage } from "./insightBundle";
import { getPatientView } from "./patientLevel";

// Patient A is 20 and stays 8 days; patients B and C are 80 and stay 1 day each.
function stays() {
  const lines = ["patient_id,icu_day,age,sex,lactate,died"];
  for (let d = 1; d <= 8; d++) lines.push(`A,${d},20,F,${1 + d},0`);
  for (const id of ["B", "C"]) lines.push(`${id},1,80,M,3,1`);
  // enough extra patients to pass the minimum-size checks
  for (let p = 0; p < 40; p++) for (let d = 1; d <= 2; d++) lines.push(`P${p},${d},${50 + (p % 2) * 10},${p % 2 ? "M" : "F"},${2 + d},${p % 4 === 0 ? 1 : 0}`);
  return parseCsvText(lines.join("\n"), "stays.csv");
}

describe("patient-level view", () => {
  it("finds the columns that stay fixed within a patient", () => {
    const view = getPatientView(stays())!;
    expect(view.idColumn).toBe("patient_id");
    expect([...view.fixed].sort()).toEqual(["age", "died", "sex"]);
    expect(view.dataset.rows).toHaveLength(43);
  });

  it("summarises age per patient, not per ICU day", () => {
    const d = stays();
    const { insights } = getInsightPage(d);
    const age = insights.continuousSummaries.find((c) => c.variable === "age")!;
    expect(age.basis).toBe("patients");
    expect(age.n).toBe(43); // patients, not 8 + 2 + 80 rows
    const lactate = insights.continuousSummaries.find((c) => c.variable === "lactate")!;
    expect(lactate.basis).toBe("days");
    expect(lactate.n).toBe(90);
    const sex = insights.categoricalBreakdowns.find((c) => c.variable === "sex")!;
    expect(sex.basis).toBe("patients");
    expect(sex.categories.reduce((n, c) => n + c.count, 0)).toBe(43);
  });

  it("counts an outcome flag per patient", () => {
    const { plan } = getInsightPage(stays());
    const died = plan.flags.find((f) => f.variable === "died")!;
    expect(died.basis).toBe("patients");
    expect(died.n).toBe(43);
  });

  it("is null when each id has one row", () => {
    expect(getPatientView(parseCsvText("patient_id,x\na,1\nb,2\nc,3", "t.csv"))).toBeNull();
  });
});
