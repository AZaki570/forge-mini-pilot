import { cached } from "./heavyCompute";
import { describeGrain, type Grain } from "./insightPlan";
import type { Dataset } from "./types";

/** Rows per id, worked out once per dataset. */
export function getGrain(dataset: Dataset): Grain {
  return cached("grain", dataset, describeGrain);
}

export interface PatientView {
  idColumn: string;
  /** Columns whose value is the same on every row of a patient (age, sex, outcome). */
  fixed: Set<string>;
  /** One row per patient (their first day), for summarising the fixed columns without counting long stays more. */
  dataset: Dataset;
}

const SAMPLE_PATIENTS = 2000;
/** Share of patients whose value may change between rows before the column counts as daily. */
const CHANGE_TOLERANCE = 0.02;

function build(dataset: Dataset): PatientView | null {
  const grain = describeGrain(dataset);
  const id = grain.idColumn;
  if (!grain.repeated || !id) return null;
  const sample = new Set<string>();
  const first = new Map<string, Map<string, string>>();
  const changed = new Map<string, Set<string>>();
  const names = dataset.columns.map((c) => c.name).filter((n) => n !== id);
  for (const n of names) changed.set(n, new Set());
  const firstRows: Dataset["rows"] = [];
  const seen = new Set<string>();
  for (const row of dataset.rows) {
    const pid = String(row[id]);
    if (!seen.has(pid)) {
      seen.add(pid);
      firstRows.push(row);
      if (sample.size < SAMPLE_PATIENTS) sample.add(pid);
    }
    if (!sample.has(pid)) continue;
    let mine = first.get(pid);
    if (!mine) {
      mine = new Map();
      first.set(pid, mine);
    }
    for (const n of names) {
      const v = row[n];
      if (v === "" || v === null || v === undefined) continue;
      const s = String(v);
      const prev = mine.get(n);
      if (prev === undefined) mine.set(n, s);
      else if (prev !== s) changed.get(n)!.add(pid);
    }
  }
  const limit = Math.max(1, sample.size) * CHANGE_TOLERANCE;
  const fixed = new Set(names.filter((n) => changed.get(n)!.size <= limit));
  return { idColumn: id, fixed, dataset: { ...dataset, id: `${dataset.id}:patients`, rows: firstRows } };
}

/** The per-patient view of a dataset with repeated rows, or null when each id has one row. Cached. */
export function getPatientView(dataset: Dataset): PatientView | null {
  return cached("patient-view", dataset, build);
}

/** Words for what a count of this variable is a count of. */
export function basisLabel(basis: "patients" | "days" | undefined, grain: Grain): string {
  if (basis === "patients") return grain.entityPlural;
  if (basis === "days") return "ICU days";
  return grain.unit;
}
