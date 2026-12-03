import { drain } from "./heavyCompute";
import {
  buildHistogram,
  finiteOnly,
  numericColumn,
  type HistogramBin,
  type DatasetInsightBundle,
} from "./datasetInsights";
import { findTimeColumn } from "./patientLookup";
import type { InsightPlan } from "./insightPlan";
import type { PatientView } from "./patientLevel";
import type { Dataset } from "./types";

export interface ColumnProfile {
  name: string;
  kind: "continuous" | "categorical";
  distinct: number;
  /** The distinct count stopped at the scan limit. */
  distinctCapped: boolean;
  missingPct: number;
  tags: string[];
  examples: string[];
}

export interface DataCheck {
  id: string;
  severity: "attention" | "note";
  title: string;
  detail: string;
  columns: string[];
}

export interface OutlierRow {
  variable: string;
  count: number;
  pct: number;
  low: number;
  high: number;
}

export interface GroupEffect {
  /** Averages are per patient (both variables are patient-level) or per ICU day. */
  basis?: "patients" | "days";
  group: string;
  measure: string;
  /** Share of the measure's variance explained by the group, 0-1. */
  eta2: number;
  levels: { level: string; mean: number; n: number }[];
}

export interface Association {
  basis?: "patients" | "days";
  a: string;
  b: string;
  /** Cramér's V, 0-1. */
  v: number;
  n: number;
}

export interface VariationRow {
  variable: string;
  /** Share of entities whose value changes between their rows, 0-100. */
  changingPct: number;
}

export interface InsightExtras {
  profile: ColumnProfile[];
  checks: DataCheck[];
  duplicates: { count: number; pct: number; scanned: number };
  outliers: OutlierRow[];
  skewed: { variable: string; skew: number }[];
  groupEffects: GroupEffect[];
  associations: Association[];
  entityRows: { histogram: HistogramBin[]; min: number; median: number; max: number } | null;
  variation: VariationRow[];
  dateRange: { column: string; from: string; to: string; days: number } | null;
  /** Set when the group, outlier and profile analyses used a sample of this many rows. */
  sampledRows: number | null;
}

const DISTINCT_CAP = 2000;
const DUP_SCAN_ROWS = 200_000;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}/;
const isBlank = (v: unknown) => v === "" || v === null || v === undefined;

/** Per-column facts from one pass over the rows. */
function scanColumns(dataset: Dataset) {
  const { rows, columns } = dataset;
  return columns.map((c) => {
    const raw = new Set<string>();
    const norm = new Set<string>();
    let missing = 0;
    let capped = false;
    let numeric = 0;
    let dates = 0;
    let looked = 0;
    for (let i = 0; i < rows.length; i++) {
      const v = rows[i]![c.name];
      if (isBlank(v)) {
        missing++;
        continue;
      }
      if (!capped) {
        const s = String(v);
        raw.add(s);
        if (c.kind === "categorical") norm.add(s.trim().toLowerCase());
        if (raw.size >= DISTINCT_CAP) capped = true;
      }
      if (looked < 2000) {
        looked++;
        const s = String(v);
        if (Number.isFinite(Number(s))) numeric++;
        if (ISO_DATE.test(s)) dates++;
      }
    }
    return {
      name: c.name,
      kind: c.kind as "continuous" | "categorical",
      missing,
      distinct: raw.size,
      normDistinct: norm.size,
      capped,
      numericShare: looked ? numeric / looked : 0,
      dateShare: looked ? dates / looked : 0,
      examples: [...raw].slice(0, 3),
    };
  });
}

function duplicateRows(dataset: Dataset): { count: number; pct: number; scanned: number } {
  const scanned = Math.min(dataset.rows.length, DUP_SCAN_ROWS);
  const seen = new Set<string>();
  let dup = 0;
  const names = dataset.columns.map((c) => c.name);
  for (let i = 0; i < scanned; i++) {
    const r = dataset.rows[i]!;
    let key = "";
    for (const n of names) key += `${r[n] ?? ""}\u0001`;
    if (seen.has(key)) dup++;
    else seen.add(key);
  }
  return { count: dup, pct: scanned ? (dup / scanned) * 100 : 0, scanned };
}

interface Coded {
  name: string;
  levels: string[];
  codes: Int32Array;
}

/** A low-cardinality or yes/no column as small integer codes (-1 for blank or other). */
function codeColumn(dataset: Dataset, name: string, levels: string[], kind: "continuous" | "categorical"): Coded {
  const index = new Map(levels.map((l, i) => [l, i]));
  const codes = new Int32Array(dataset.rows.length).fill(-1);
  for (let i = 0; i < dataset.rows.length; i++) {
    const v = dataset.rows[i]![name];
    if (isBlank(v)) continue;
    const key = kind === "continuous" ? String(Number(v)) : String(v);
    const k = index.get(key);
    if (k !== undefined) codes[i] = k;
  }
  return { name, levels, codes };
}

function groupColumns(dataset: Dataset, insights: DatasetInsightBundle, plan: InsightPlan, skip: Set<string>): Coded[] {
  const out: Coded[] = [];
  const flagNames = new Set(plan.flags.map((f) => f.variable));
  for (const f of plan.flags.slice(0, 4)) {
    const cont = insights.continuousSummaries.some((c) => c.variable === f.variable);
    if (cont) out.push({ ...codeColumn(dataset, f.variable, ["0", "1"], "continuous"), levels: ["no", "yes"] });
    else {
      const cat = insights.categoricalBreakdowns.find((c) => c.variable === f.variable);
      const levels = (cat?.categories ?? []).map((c) => c.value).filter((v) => v !== "Other");
      out.push(codeColumn(dataset, f.variable, levels, "categorical"));
    }
  }
  for (const cat of plan.categories.filter((c) => !skip.has(c.variable)).slice(0, 6)) {
    if (flagNames.has(cat.variable)) continue;
    const levels = cat.categories.map((c) => c.value).filter((v) => v !== "Other");
    out.push(codeColumn(dataset, cat.variable, levels, "categorical"));
  }
  return out;
}

function groupEffects(
  dataset: Dataset,
  groups: Coded[],
  measures: string[],
  include: (group: string, measure: string) => boolean = () => true,
): GroupEffect[] {
  const out: GroupEffect[] = [];
  const cols = new Map(measures.map((m) => [m, numericColumn(dataset.rows, m)]));
  for (const g of groups) {
    for (const m of measures) {
      if (m === g.name || !include(g.name, m)) continue;
      const y = cols.get(m)!;
      const k = g.levels.length;
      const n = new Float64Array(k);
      const sum = new Float64Array(k);
      let total = 0;
      let totalN = 0;
      for (let i = 0; i < y.length; i++) {
        const c = g.codes[i]!;
        const v = y[i]!;
        if (c < 0 || v !== v) continue;
        n[c]!++;
        sum[c]! += v;
        total += v;
        totalN++;
      }
      const keep = [...Array(k).keys()].filter((l) => n[l]! >= 5);
      if (keep.length < 2 || totalN < 30) continue;
      const grand = total / totalN;
      let ssb = 0;
      for (const l of keep) ssb += n[l]! * (sum[l]! / n[l]! - grand) ** 2;
      let sst = 0;
      for (let i = 0; i < y.length; i++) {
        const c = g.codes[i]!;
        const v = y[i]!;
        if (c < 0 || v !== v) continue;
        sst += (v - grand) ** 2;
      }
      if (sst <= 0) continue;
      out.push({
        group: g.name,
        measure: m,
        eta2: Math.min(1, ssb / sst),
        levels: keep.map((l) => ({ level: g.levels[l]!, mean: sum[l]! / n[l]!, n: n[l]! })),
      });
    }
  }
  return out.filter((e) => e.eta2 >= 0.01).sort((a, b) => b.eta2 - a.eta2).slice(0, 8);
}

function cramersV(a: Coded, b: Coded): { v: number; n: number } {
  const ra = a.levels.length;
  const rb = b.levels.length;
  const table = new Float64Array(ra * rb);
  let n = 0;
  for (let i = 0; i < a.codes.length; i++) {
    const x = a.codes[i]!;
    const y = b.codes[i]!;
    if (x < 0 || y < 0) continue;
    table[x * rb + y]!++;
    n++;
  }
  if (n < 30) return { v: 0, n };
  const rowT = new Float64Array(ra);
  const colT = new Float64Array(rb);
  for (let x = 0; x < ra; x++)
    for (let y = 0; y < rb; y++) {
      rowT[x]! += table[x * rb + y]!;
      colT[y]! += table[x * rb + y]!;
    }
  const liveR = [...rowT].filter((t) => t > 0).length;
  const liveC = [...colT].filter((t) => t > 0).length;
  if (liveR < 2 || liveC < 2) return { v: 0, n };
  let chi = 0;
  for (let x = 0; x < ra; x++)
    for (let y = 0; y < rb; y++) {
      const e = (rowT[x]! * colT[y]!) / n;
      if (e > 0) chi += (table[x * rb + y]! - e) ** 2 / e;
    }
  return { v: Math.sqrt(chi / (n * (Math.min(liveR, liveC) - 1))), n };
}

function entityStructure(dataset: Dataset, idColumn: string, columns: string[]) {
  const counts = new Map<string, number>();
  for (const r of dataset.rows) {
    const id = String(r[idColumn]);
    counts.set(id, (counts.get(id) ?? 0) + 1);
  }
  const sizes = Float64Array.from(counts.values());
  const sorted = Float64Array.from(sizes).sort();
  const mid = Math.floor(sorted.length / 2);
  const median = sorted.length % 2 ? sorted[mid]! : (sorted[mid - 1]! + sorted[mid]!) / 2;
  const entityRows = {
    histogram: buildHistogram(sizes, Math.min(8, Math.max(2, new Set(sizes).size))),
    min: sorted[0]!,
    median,
    max: sorted[sorted.length - 1]!,
  };
  // Which variables change within one entity? Look at a sample of entities, all of their rows.
  const sample = new Set([...counts.keys()].slice(0, 2000));
  const seen = new Map<string, Map<string, string>>();
  const changed = new Map<string, Set<string>>(columns.map((c) => [c, new Set()]));
  for (const r of dataset.rows) {
    const id = String(r[idColumn]);
    if (!sample.has(id)) continue;
    let first = seen.get(id);
    if (!first) {
      first = new Map();
      seen.set(id, first);
    }
    for (const c of columns) {
      const v = r[c];
      if (isBlank(v)) continue;
      const s = String(v);
      const prev = first.get(c);
      if (prev === undefined) first.set(c, s);
      else if (prev !== s) changed.get(c)!.add(id);
    }
  }
  const variation: VariationRow[] = columns
    .map((c) => ({ variable: c, changingPct: (changed.get(c)!.size / Math.max(sample.size, 1)) * 100 }))
    .sort((a, b) => b.changingPct - a.changingPct);
  return { entityRows, variation };
}

function dateSpan(dataset: Dataset, idColumn: string | null) {
  const col = findTimeColumn(dataset, idColumn ?? "");
  if (!col) return null;
  let lo = Infinity;
  let hi = -Infinity;
  let hits = 0;
  for (const r of dataset.rows) {
    const v = r[col];
    if (typeof v !== "string" || !ISO_DATE.test(v)) continue;
    const t = Date.parse(v);
    if (Number.isNaN(t)) continue;
    hits++;
    if (t < lo) lo = t;
    if (t > hi) hi = t;
  }
  if (hits < Math.max(5, dataset.rows.length * 0.5)) return null;
  const f = (t: number) => new Date(t).toISOString().slice(0, 10);
  return { column: col, from: f(lo), to: f(hi), days: Math.round((hi - lo) / 86_400_000) + 1 };
}

/** Rows used for the deeper analyses on very large files. Counts and totals elsewhere on the page use every row. */
export const EXTRAS_SAMPLE_ROWS = 150_000;

function strideSample(dataset: Dataset, max: number): Dataset {
  if (dataset.rows.length <= max) return dataset;
  const step = dataset.rows.length / max;
  const rows = [];
  for (let i = 0; i < max; i++) rows.push(dataset.rows[Math.floor(i * step)]!);
  return { ...dataset, rows };
}

export function computeInsightExtras(
  full: Dataset,
  insights: DatasetInsightBundle,
  plan: InsightPlan,
  view: PatientView | null = null,
): InsightExtras {
  return drain(insightExtrasSteps(full, insights, plan, view));
}

/** The same work with a yield between its passes, for the background run. */
export function* insightExtrasSteps(
  full: Dataset,
  insights: DatasetInsightBundle,
  plan: InsightPlan,
  view: PatientView | null = null,
): Generator<void, InsightExtras> {
  const dataset = strideSample(full, EXTRAS_SAMPLE_ROWS);
  const sampled = dataset !== full;
  const n = dataset.rows.length;
  const scanRows = scanColumns(dataset);
  yield;
  // Patient-level columns are profiled on one row per patient, daily ones on the ICU-day rows.
  const scanPatients = view ? new Map(scanColumns(view.dataset).map((s) => [s.name, s])) : null;
  const scan = scanRows.map((s) => (view && scanPatients && view.fixed.has(s.name) ? scanPatients.get(s.name) ?? s : s));
  const sourceOf = (name: string): Dataset => (view && view.fixed.has(name) ? view.dataset : dataset);
  const summaries = new Map(insights.continuousSummaries.map((c) => [c.variable, c]));
  const flagSet = new Set(plan.flags.map((f) => f.variable));

  yield;
  // Outliers: beyond 1.5 x IQR from the quartiles.
  const outliers: OutlierRow[] = [];
  for (const c of plan.distributions) {
    if (c.n < 30 || c.q1 === undefined || c.q3 === undefined) continue;
    const iqr = c.q3 - c.q1;
    if (iqr <= 0) continue;
    const low = c.q1 - 1.5 * iqr;
    const high = c.q3 + 1.5 * iqr;
    const values = finiteOnly(numericColumn(sourceOf(c.variable).rows, c.variable));
    let count = 0;
    for (let i = 0; i < values.length; i++) if (values[i]! < low || values[i]! > high) count++;
    if (count > 0) outliers.push({ variable: c.variable, count, pct: (count / values.length) * 100, low, high });
  }
  outliers.sort((a, b) => b.pct - a.pct);

  const skewed = plan.distributions
    .filter((c) => c.n >= 30 && Math.abs(c.skew ?? 0) >= 1)
    .map((c) => ({ variable: c.variable, skew: c.skew! }))
    .sort((a, b) => Math.abs(b.skew) - Math.abs(a.skew));

  const outlierPct = new Map(outliers.map((o) => [o.variable, o.pct]));
  const profile: ColumnProfile[] = scan.map((s) => {
    const tags: string[] = [];
    const sum = summaries.get(s.name);
    const rowsHere = sourceOf(s.name).rows.length;
    const missingPct = rowsHere ? (s.missing / rowsHere) * 100 : 0;
    if (s.distinct <= 1 && n > 1) tags.push("one value");
    if (flagSet.has(s.name)) tags.push("yes/no");
    if (missingPct >= 50) tags.push("mostly empty");
    if (s.kind === "categorical" && !s.capped && n > 1 && s.distinct / Math.max(n - s.missing, 1) > 0.9 && s.distinct > 24) tags.push("ID-like");
    if (s.kind === "categorical" && s.dateShare >= 0.9) tags.push("dates as text");
    if (s.kind === "categorical" && s.numericShare >= 0.5) tags.push("numbers mixed with text");
    if (sum && (sum.zeroPct ?? 0) >= 50 && !flagSet.has(s.name)) tags.push("mostly zeros");
    if (sum && Math.abs(sum.skew ?? 0) >= 1 && !flagSet.has(s.name)) tags.push("skewed");
    if ((outlierPct.get(s.name) ?? 0) >= 2) tags.push("outliers");
    return {
      name: s.name,
      kind: s.kind,
      distinct: s.distinct,
      distinctCapped: s.capped,
      missingPct,
      tags,
      examples: s.examples,
    };
  });

  yield;
  const duplicates = duplicateRows(full);

  yield;
  // Dates and day counters would "explain" anything that drifts over time; they are not groups or measures here.
  const timeLike = (name: string) => /(^|_)(date|datetime|timestamp|day|days|time|hour|hours|index)$/i.test(name);
  const skip = new Set(scan.filter((s) => s.dateShare >= 0.9 || timeLike(s.name)).map((s) => s.name));
  const groups = groupColumns(dataset, insights, plan, skip);
  const measures = plan.distributions.filter((c) => !skip.has(c.variable)).slice(0, 12).map((c) => c.variable);
  const both = (g: string, m: string) => Boolean(view && view.fixed.has(g) && view.fixed.has(m));
  // A pair of patient-level variables is compared across patients; any pair with a daily measurement across ICU days.
  const rowEffects = groups.length && measures.length ? groupEffects(dataset, groups, measures, (g, m) => !both(g, m)) : [];
  yield;
  const patientGroups = view ? groupColumns(view.dataset, insights, plan, skip).filter((g) => view.fixed.has(g.name)) : [];
  const patientMeasures = view ? measures.filter((m) => view.fixed.has(m)) : [];
  const patientEffects =
    view && patientGroups.length && patientMeasures.length
      ? groupEffects(view.dataset, patientGroups, patientMeasures, () => true).map((e) => ({ ...e, basis: "patients" as const }))
      : [];
  const effects = [...rowEffects.map((e) => ({ ...e, basis: view ? ("days" as const) : undefined })), ...patientEffects]
    .sort((a, b) => b.eta2 - a.eta2)
    .slice(0, 8);

  yield;
  const associations: Association[] = [];
  const patientByName = new Map(patientGroups.map((g) => [g.name, g]));
  for (let i = 0; i < groups.length; i++) {
    for (let j = i + 1; j < groups.length; j++) {
      const a = groups[i]!;
      const b = groups[j]!;
      const perPatient = both(a.name, b.name) && patientByName.has(a.name) && patientByName.has(b.name);
      const { v, n: shared } = perPatient ? cramersV(patientByName.get(a.name)!, patientByName.get(b.name)!) : cramersV(a, b);
      if (v >= 0.1) associations.push({ a: a.name, b: b.name, v, n: shared, basis: view ? (perPatient ? "patients" : "days") : undefined });
    }
  }
  associations.sort((a, b) => b.v - a.v);

  yield;
  const idColumn = plan.grain.idColumn;
  const structure =
    plan.grain.repeated && idColumn
      ? entityStructure(
          full,
          idColumn,
          dataset.columns.map((c) => c.name).filter((c) => c !== idColumn).slice(0, 60),
        )
      : null;

  yield;
  const checks = buildChecks({ dataset: full, profile, duplicates, outliers, plan });

  yield;
  return {
    profile,
    checks,
    duplicates,
    outliers: outliers.slice(0, 10),
    skewed: skewed.slice(0, 10),
    groupEffects: effects,
    associations: associations.slice(0, 8),
    entityRows: structure?.entityRows ?? null,
    variation: structure?.variation ?? [],
    dateRange: dateSpan(full, idColumn),
    sampledRows: sampled ? n : null,
  };
}

function buildChecks(input: {
  dataset: Dataset;
  profile: ColumnProfile[];
  duplicates: { count: number; pct: number; scanned: number };
  outliers: OutlierRow[];
  plan: InsightPlan;
}): DataCheck[] {
  const { dataset, profile, duplicates, outliers } = input;
  const out: DataCheck[] = [];
  const named = (tag: string) => profile.filter((p) => p.tags.includes(tag)).map((p) => p.name);
  const fmt = (v: number) => (v >= 10 ? v.toFixed(0) : v.toFixed(1));

  if (duplicates.count > 0) {
    out.push({
      id: "duplicates",
      severity: duplicates.pct >= 1 ? "attention" : "note",
      title: `${duplicates.count.toLocaleString("en-US")} duplicate ${duplicates.count === 1 ? "row" : "rows"} (${duplicates.pct < 0.1 ? "under 0.1" : fmt(duplicates.pct)}%)`,
      detail: `Rows identical in every column to an earlier row${duplicates.scanned < dataset.rows.length ? `, among the first ${duplicates.scanned.toLocaleString("en-US")} rows` : ""}. They count twice in totals and averages.`,
      columns: [],
    });
  }
  const mostlyEmpty = named("mostly empty");
  if (mostlyEmpty.length)
    out.push({ id: "mostly-empty", severity: "attention", title: `${mostlyEmpty.length} mostly empty ${mostlyEmpty.length === 1 ? "variable" : "variables"}`, detail: "Half or more of the values are blank, so anything using them covers few rows.", columns: mostlyEmpty });
  const one = named("one value");
  if (one.length) out.push({ id: "one-value", severity: "note", title: `${one.length} ${one.length === 1 ? "variable has" : "variables have"} one value`, detail: "Constant columns can't separate groups and can be ignored.", columns: one });
  const ids = named("ID-like");
  if (ids.length) out.push({ id: "id-like", severity: "note", title: `${ids.length} ID-like ${ids.length === 1 ? "column" : "columns"}`, detail: "Nearly every value is different, so these identify rows and are left out of group charts.", columns: ids });
  const dates = named("dates as text");
  if (dates.length) out.push({ id: "dates-text", severity: "note", title: `${dates.length} ${dates.length === 1 ? "column holds" : "columns hold"} dates stored as text`, detail: "Treated as categories. Sorting and date ranges need the date form.", columns: dates });
  const mixed = named("numbers mixed with text");
  if (mixed.length) out.push({ id: "mixed", severity: "attention", title: `${mixed.length} ${mixed.length === 1 ? "column mixes" : "columns mix"} numbers and text`, detail: "Some entries are numbers and some are words (such as \"unknown\"), so the column is read as categories. Averages would skip it.", columns: mixed });
  const zeros = named("mostly zeros");
  if (zeros.length) out.push({ id: "zeros", severity: "note", title: `${zeros.length} ${zeros.length === 1 ? "variable is" : "variables are"} mostly zero`, detail: "Half or more of the values are exactly 0. Means describe the few non-zero rows poorly; check medians and counts instead.", columns: zeros });
  const heavy = outliers.filter((o) => o.pct >= 5);
  if (heavy.length) out.push({ id: "outliers", severity: "attention", title: `${heavy.length} ${heavy.length === 1 ? "variable has" : "variables have"} many unusual values`, detail: "5% or more of the values sit far outside the typical range (beyond 1.5 times the middle-half spread).", columns: heavy.map((o) => o.variable) });

  // Labels that differ only by case or spacing, such as "Male" and "male ".
  const inconsistent: string[] = [];
  for (const c of dataset.columns) {
    if (c.kind !== "categorical") continue;
    const raw = new Set<string>();
    const norm = new Set<string>();
    for (let i = 0; i < Math.min(dataset.rows.length, 50_000); i++) {
      const v = dataset.rows[i]![c.name];
      if (isBlank(v)) continue;
      raw.add(String(v));
      norm.add(String(v).trim().toLowerCase());
      if (raw.size > 500) break;
    }
    if (raw.size > norm.size && raw.size <= 500) inconsistent.push(c.name);
  }
  if (inconsistent.length) out.push({ id: "labels", severity: "attention", title: `${inconsistent.length} ${inconsistent.length === 1 ? "column has" : "columns have"} inconsistent labels`, detail: "The same label is written in more than one way (case or spaces), which splits one group into several.", columns: inconsistent });

  return out;
}
