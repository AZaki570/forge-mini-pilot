import type { Dataset, DatasetRecord } from "./types";

const blank = (v: unknown) => v === "" || v === null || v === undefined;

/** The column that identifies a patient: `patient_id`, else the first column named like an id. */
export function findIdColumn(dataset: Dataset): string | null {
  const names = dataset.columns.map((c) => c.name);
  if (names.includes("patient_id")) return "patient_id";
  return names.find((n) => /(^|_)(id|mrn)$/i.test(n)) ?? null;
}

const TIME_NAME = /(^|_)(calendar_date|date|datetime|timestamp|day|days|time|hour|hours)$/i;

/** The column that orders a patient's rows, preferring real dates over day counters. */
export function findTimeColumn(dataset: Dataset, exclude: string): string | null {
  const names = dataset.columns.map((c) => c.name).filter((n) => n !== exclude && TIME_NAME.test(n));
  // A per-day stamp beats an admission date that repeats on every row.
  return (
    names.find((n) => /^calendar_date$/i.test(n)) ??
    names.find((n) => /^(date|datetime|timestamp)$/i.test(n)) ??
    names.find((n) => /(^|_)day$/i.test(n)) ??
    names.find((n) => /date|time/i.test(n)) ??
    names[0] ??
    null
  );
}

function timeValue(v: unknown): number | null {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  if (typeof v !== "string" || !v.trim()) return null;
  const t = Date.parse(v);
  if (!Number.isNaN(t)) return t;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

export interface PatientRecord {
  id: string;
  rows: DatasetRecord[];
  /** Column the rows are ordered by, or null when none was found (rows stay in file order). */
  orderedBy: string | null;
  /** Same value on every row (demographics, outcomes). */
  fixed: { column: string; value: string | number }[];
  /** Columns whose value changes between rows (daily measurements, visits). */
  varying: string[];
}

const same = (a: unknown, b: unknown) => String(a ?? "") === String(b ?? "");

export function lookupPatient(dataset: Dataset, idColumn: string, rawId: string): PatientRecord | null {
  const id = rawId.trim();
  if (!id) return null;
  let rows = dataset.rows.filter((r) => String(r[idColumn]) === id);
  if (rows.length === 0) {
    const folded = id.toLowerCase();
    rows = dataset.rows.filter((r) => String(r[idColumn]).trim().toLowerCase() === folded);
  }
  if (rows.length === 0) return null;

  const orderedBy = findTimeColumn(dataset, idColumn);
  if (orderedBy) {
    rows = rows
      .map((row, i) => ({ row, i, t: timeValue(row[orderedBy]) }))
      .sort((a, b) => (a.t === null ? 1 : b.t === null ? -1 : a.t - b.t) || a.i - b.i)
      .map((x) => x.row);
  }

  const fixed: PatientRecord["fixed"] = [];
  const varying: string[] = [];
  for (const { name } of dataset.columns) {
    if (name === idColumn) continue;
    const first = rows[0]![name];
    if (rows.every((r) => same(r[name], first))) {
      if (!blank(first)) fixed.push({ column: name, value: first as string | number });
    } else {
      varying.push(name);
    }
  }
  return { id: String(rows[0]![idColumn]), rows, orderedBy, fixed, varying };
}

/** IDs that start with (then contain) the query, in dataset order, for type-ahead. */
export function suggestIds(dataset: Dataset, idColumn: string, query: string, limit = 8): string[] {
  const q = query.trim().toLowerCase();
  const seen = new Set<string>();
  const starts: string[] = [];
  const contains: string[] = [];
  for (const r of dataset.rows) {
    const id = String(r[idColumn] ?? "");
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const low = id.toLowerCase();
    if (!q || low.startsWith(q)) starts.push(id);
    else if (low.includes(q)) contains.push(id);
    if (starts.length >= limit) break;
  }
  return [...starts, ...contains].slice(0, limit);
}

/** How many distinct IDs contain the query (all of them when it is empty). */
export function countMatchingIds(dataset: Dataset, idColumn: string, query: string): number {
  const q = query.trim().toLowerCase();
  const ids = new Set<string>();
  for (const r of dataset.rows) {
    const id = String(r[idColumn] ?? "");
    if (id && (!q || id.toLowerCase().includes(q))) ids.add(id);
  }
  return ids.size;
}

export function countPatients(dataset: Dataset, idColumn: string): number {
  return new Set(dataset.rows.map((r) => String(r[idColumn]))).size;
}

/** SQL that pulls one patient's rows, with the id safely quoted. */
export function patientSql(idColumn: string, id: string): string {
  const col = /^[a-z_][a-z0-9_]*$/.test(idColumn) ? idColumn : `"${idColumn.replace(/"/g, '""')}"`;
  return `SELECT *\nFROM patients\nWHERE ${col} = '${id.replace(/'/g, "''")}'`;
}
