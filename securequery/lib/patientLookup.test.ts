import { describe, expect, it } from "vitest";
import { countPatients, findIdColumn, findTimeColumn, lookupPatient, patientSql, suggestIds } from "./patientLookup";
import type { Dataset } from "./types";

const dataset = {
  id: "d",
  name: "d",
  fileName: "d.csv",
  dictionaryFileName: "",
  dictionary: [],
  mountedAt: "",
  columns: ["patient_id", "sex", "day", "hr"].map((name) => ({ name, kind: "categorical" as const })),
  rows: [
    { patient_id: "P1", sex: "F", day: 1, hr: 80 },
    { patient_id: "P1", sex: "F", day: 2, hr: 85 },
    { patient_id: "P10", sex: "M", day: 1, hr: 70 },
    { patient_id: "p2", sex: "M", day: 1, hr: "" },
  ],
} as Dataset;

describe("patient lookup", () => {
  it("finds the id column", () => {
    expect(findIdColumn(dataset)).toBe("patient_id");
    expect(findIdColumn({ ...dataset, columns: [{ name: "subject_id", kind: "categorical" }] } as Dataset)).toBe("subject_id");
    expect(findIdColumn({ ...dataset, columns: [{ name: "age", kind: "continuous" }] } as Dataset)).toBeNull();
  });

  it("splits fixed attributes from values that change over time", () => {
    const rec = lookupPatient(dataset, "patient_id", " P1 ")!;
    expect(rec.rows).toHaveLength(2);
    expect(rec.fixed).toEqual([{ column: "sex", value: "F" }]);
    expect(rec.varying).toEqual(["day", "hr"]);
  });

  it("matches exactly first, then ignoring case, and misses cleanly", () => {
    expect(lookupPatient(dataset, "patient_id", "P1")!.rows).toHaveLength(2);
    expect(lookupPatient(dataset, "patient_id", "P2")!.id).toBe("p2");
    expect(lookupPatient(dataset, "patient_id", "P")).toBeNull();
    expect(lookupPatient(dataset, "patient_id", "  ")).toBeNull();
  });

  it("suggests and counts", () => {
    expect(suggestIds(dataset, "patient_id", "p1")).toEqual(["P1", "P10"]);
    expect(countPatients(dataset, "patient_id")).toBe(3);
  });

  it("quotes ids in SQL", () => {
    expect(patientSql("patient_id", "O'Brien")).toBe("SELECT *\nFROM patients\nWHERE patient_id = 'O''Brien'");
  });

  it("orders a patient's rows by their time column, not file order", () => {
    const shuffled = {
      ...dataset,
      columns: ["patient_id", "calendar_date", "icu_day", "hr"].map((name) => ({ name, kind: "categorical" as const })),
      rows: [
        { patient_id: "P1", calendar_date: "2025-03-03", icu_day: 3, hr: 90 },
        { patient_id: "P1", calendar_date: "2025-03-01", icu_day: 1, hr: 70 },
        { patient_id: "P1", calendar_date: "2025-03-02", icu_day: 2, hr: 80 },
      ],
    } as Dataset;
    expect(findTimeColumn(shuffled, "patient_id")).toBe("calendar_date");
    const withAdmit = { ...shuffled, columns: [...shuffled.columns, { name: "icu_admit_date", kind: "categorical" as const }] } as Dataset;
    expect(findTimeColumn(withAdmit, "patient_id")).toBe("calendar_date");
    const rec = lookupPatient(shuffled, "patient_id", "P1")!;
    expect(rec.orderedBy).toBe("calendar_date");
    expect(rec.rows.map((r) => r.hr)).toEqual([70, 80, 90]);
    // The fixture above only has a `day` counter, which is still used to order rows.
    expect(lookupPatient(dataset, "patient_id", "P1")!.orderedBy).toBe("day");
  });
});
