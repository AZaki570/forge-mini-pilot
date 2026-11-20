import { codebookForDataset } from "./codebook";
import { fmtNum } from "./stats";
import type { ColumnMeta, Dataset, DatasetRecord } from "./types";

export interface DatasetOverview {
  rowCount: number;
  columnCount: number;
  continuousCount: number;
  categoricalCount: number;
  completenessPct: number;
  dictionaryEntries: number;
}

/** What one counted unit is: a patient (fixed within a patient) or an ICU day (one row). */
export type Basis = "patients" | "days";

export interface MissingnessRow {
  basis?: Basis;
  variable: string;
  missing: number;
  missingPct: number;
  present: number;
}

export interface HistogramBin {
  bin: string;
  count: number;
}

export interface ContinuousSummary {
  basis?: Basis;
  variable: string;
  label: string;
  n: number;
  missingPct: number;
  mean: number;
  sd: number;
  median: number;
  min: number;
  max: number;
  histogram: HistogramBin[];
  q1?: number;
  q3?: number;
  p5?: number;
  p95?: number;
  /** Sample skewness; 0 is symmetric, beyond ±1 is clearly lopsided. */
  skew?: number;
  /** Share of values that are exactly zero, 0-100. */
  zeroPct?: number;
}

export interface CategoricalBreakdown {
  basis?: Basis;
  variable: string;
  label: string;
  total: number;
  categories: { value: string; count: number; pct: number }[];
}

export interface DomainSlice {
  domain: string;
  count: number;
}

export interface CorrelationPair {
  varA: string;
  varB: string;
  r: number;
}

export interface DatasetInsightBundle {
  overview: DatasetOverview;
  missingness: MissingnessRow[];
  typeMix: { type: string; count: number }[];
  domains: DomainSlice[];
  continuousSummaries: ContinuousSummary[];
  categoricalBreakdowns: CategoricalBreakdown[];
  topCorrelations: CorrelationPair[];
  /** A longer ranked list than topCorrelations, for the "show more" controls. */
  moreCorrelations?: CorrelationPair[];
  spotlightKpis: { label: string; value: string; sub: string }[];
}

const ID_NAME_HINTS = /^(id|.*_id|patient_id|subject_id|usubjid|record_id)$/i;

function isEmpty(v: unknown): boolean {
  return v === "" || v === null || v === undefined;
}

function labelFor(dataset: Dataset, variable: string): string {
  const entry = dataset.dictionary.find((d) => d.variable === variable);
  return entry?.label ?? variable.replace(/_/g, " ");
}

function uniqueNonMissing(rows: DatasetRecord[], column: string): number {
  const s = new Set<unknown>();
  for (const r of rows) {
    const v = r[column];
    if (!isEmpty(v)) s.add(v);
  }
  return s.size;
}

function isHighCardinalityId(
  column: ColumnMeta,
  rows: DatasetRecord[],
): boolean {
  const n = rows.length;
  if (n === 0) return true;
  // Only an ID-like name or a categorical column can count as an identifier: skip the full scan for the rest.
  const nameHint = ID_NAME_HINTS.test(column.name);
  if (!nameHint && column.kind !== "categorical") return false;
  const uniques = uniqueNonMissing(rows, column.name);
  if (nameHint && uniques / n > 0.85) return true;
  return column.kind === "categorical" && uniques > 24 && uniques / n > 0.9;
}

/** One column as numbers, NaN where the cell is blank or not a number. */
export function numericColumn(rows: DatasetRecord[], name: string): Float64Array {
  const out = new Float64Array(rows.length);
  for (let i = 0; i < rows.length; i++) {
    const v = rows[i]![name];
    out[i] = v === "" || v === null || v === undefined ? NaN : Number(v);
    if (!Number.isFinite(out[i]!)) out[i] = NaN;
  }
  return out;
}

export function finiteOnly(values: ArrayLike<number>): Float64Array {
  const out = new Float64Array(values.length);
  let n = 0;
  for (let i = 0; i < values.length; i++) {
    const v = values[i]!;
    if (v === v) out[n++] = v;
  }
  return out.subarray(0, n);
}

/** Pearson r over the rows where both columns have a value, in two passes and without building arrays. */
function pairwisePearson(a: Float64Array, b: Float64Array): { r: number; n: number } {
  let n = 0;
  let sa = 0;
  let sb = 0;
  for (let i = 0; i < a.length; i++) {
    const x = a[i]!;
    const y = b[i]!;
    if (x === x && y === y) {
      n++;
      sa += x;
      sb += y;
    }
  }
  if (n < 3) return { r: 0, n };
  const ma = sa / n;
  const mb = sb / n;
  let num = 0;
  let dx = 0;
  let dy = 0;
  for (let i = 0; i < a.length; i++) {
    const x = a[i]!;
    const y = b[i]!;
    if (x === x && y === y) {
      const p = x - ma;
      const q = y - mb;
      num += p * q;
      dx += p * p;
      dy += q * q;
    }
  }
  const denom = Math.sqrt(dx * dy);
  return { r: denom === 0 ? 0 : num / denom, n };
}

/** Linear-interpolated quantile of an ascending array. */
export function quantileSorted(sorted: ArrayLike<number>, p: number): number {
  const n = sorted.length;
  if (n === 0) return NaN;
  const pos = (n - 1) * p;
  const lo = Math.floor(pos);
  const hi = Math.ceil(pos);
  return sorted[lo]! + (sorted[hi]! - sorted[lo]!) * (pos - lo);
}

export function buildHistogram(
  values: ArrayLike<number>,
  bins = 8,
): HistogramBin[] {
  if (values.length === 0) return [];
  // Loops, not Math.min(...values): spreading a large array overflows the call stack.
  let min = Infinity;
  let max = -Infinity;
  for (let i = 0; i < values.length; i++) {
    const v = values[i]!;
    if (v < min) min = v;
    if (v > max) max = v;
  }
  if (min === max) {
    return [{ bin: fmtNum(min, 1), count: values.length }];
  }
  const width = (max - min) / bins;
  const lows = Array.from({ length: bins }, (_, i) => min + i * width);
  const counts = new Array<number>(bins).fill(0);
  for (let i = 0; i < values.length; i++) {
    const v = values[i]!;
    // Start from the arithmetic guess, then settle on the bin whose range [lo, hi) holds v (the last bin includes max).
    let k = Math.min(bins - 1, Math.max(0, Math.floor((v - min) / width)));
    while (k > 0 && v < lows[k]!) k--;
    while (k < bins - 1 && v >= lows[k + 1]!) k++;
    counts[k]!++;
  }
  return lows.map((lo, i) => {
    const hi = i === bins - 1 ? max : lo + width;
    return { bin: `${fmtNum(lo, 0)}–${fmtNum(hi, 0)}`, count: counts[i]! };
  });
}

export function computeDatasetInsights(dataset: Dataset): DatasetInsightBundle {
  const { rows, columns } = dataset;
  const n = rows.length;

  let missingCells = 0;
  const missingness: MissingnessRow[] = columns.map((c) => {
    let missing = 0;
    for (const r of rows) {
      if (isEmpty(r[c.name])) missing++;
    }
    missingCells += missing;
    const present = n - missing;
    return {
      variable: c.name,
      missing,
      present,
      missingPct: n ? (missing / n) * 100 : 0,
    };
  });
  missingness.sort((a, b) => b.missingPct - a.missingPct);

  const continuous = columns.filter((c) => c.kind === "continuous");
  const categorical = columns.filter((c) => c.kind === "categorical");

  const totalCells = n * columns.length;
  const completenessPct = totalCells
    ? ((totalCells - missingCells) / totalCells) * 100
    : 100;

  const codebook = codebookForDataset(dataset);
  const domainMap = new Map<string, number>();
  for (const e of codebook) {
    domainMap.set(e.cdiscDomain, (domainMap.get(e.cdiscDomain) ?? 0) + 1);
  }
  const domains = [...domainMap.entries()]
    .map(([domain, count]) => ({ domain, count }))
    .sort((a, b) => b.count - a.count);

  // Each continuous column as numbers once; everything below reuses these.
  const numeric = new Map<string, Float64Array>();
  for (const c of continuous) numeric.set(c.name, numericColumn(rows, c.name));

  const continuousSummaries: ContinuousSummary[] = continuous
    .filter((c) => !isHighCardinalityId(c, rows))
    .map((c) => {
      const values = finiteOnly(numeric.get(c.name)!);
      const count = values.length;
      let sum = 0;
      let min = Infinity;
      let max = -Infinity;
      for (let i = 0; i < count; i++) {
        const v = values[i]!;
        sum += v;
        if (v < min) min = v;
        if (v > max) max = v;
      }
      const mean = count ? sum / count : NaN;
      let squares = 0;
      for (let i = 0; i < count; i++) squares += (values[i]! - mean) ** 2;
      const sd = count < 2 ? 0 : Math.sqrt(squares / (count - 1));
      let median = NaN;
      let q1: number | undefined;
      let q3: number | undefined;
      let p5: number | undefined;
      let p95: number | undefined;
      if (count) {
        const sorted = Float64Array.from(values).sort();
        const mid = Math.floor(count / 2);
        median = count % 2 === 0 ? (sorted[mid - 1]! + sorted[mid]!) / 2 : sorted[mid]!;
        q1 = quantileSorted(sorted, 0.25);
        q3 = quantileSorted(sorted, 0.75);
        p5 = quantileSorted(sorted, 0.05);
        p95 = quantileSorted(sorted, 0.95);
      }
      let cubes = 0;
      let zeros = 0;
      for (let i = 0; i < count; i++) {
        const v = values[i]!;
        if (v === 0) zeros++;
        if (sd > 0) cubes += ((v - mean) / sd) ** 3;
      }
      const skew = count >= 3 && sd > 0 ? cubes / count : 0;
      return {
        variable: c.name,
        label: labelFor(dataset, c.name),
        n: count,
        missingPct: n ? ((n - count) / n) * 100 : 0,
        mean,
        sd,
        median,
        min: count ? min : NaN,
        max: count ? max : NaN,
        histogram: buildHistogram(values),
        q1,
        q3,
        p5,
        p95,
        skew,
        zeroPct: count ? (zeros / count) * 100 : 0,
      };
    })
    .sort((a, b) => b.n - a.n);

  const categoricalBreakdowns: CategoricalBreakdown[] = categorical
    .filter((c) => !isHighCardinalityId(c, rows))
    .map((c) => {
      const counts = new Map<string, number>();
      let missing = 0;
      for (const r of rows) {
        const v = r[c.name];
        if (isEmpty(v)) {
          missing++;
          continue;
        }
        const key = String(v);
        counts.set(key, (counts.get(key) ?? 0) + 1);
      }
      const categories = [...counts.entries()]
        .map(([value, count]) => ({
          value,
          count,
          pct: n ? (count / n) * 100 : 0,
        }))
        .sort((a, b) => b.count - a.count)
        .slice(0, 10);
      const levelCount = counts.size;
      return {
        variable: c.name,
        label: labelFor(dataset, c.name),
        total: n - missing,
        categories,
        levelCount,
      };
    })
    .filter((c) => c.levelCount > 0 && c.levelCount <= 12)
    .map(({ levelCount: _lc, ...rest }) => rest)
    .sort((a, b) => b.total - a.total)
    .slice(0, 6);

  // Pairs use only the rows where both values exist. A blank is missing, never 0.
  const numericCols = continuous
    .map((c) => c.name)
    .filter((name) => finiteOnly(numeric.get(name)!).length >= 8);

  const pairs: CorrelationPair[] = [];
  for (let i = 0; i < numericCols.length; i++) {
    for (let j = i + 1; j < numericCols.length; j++) {
      const a = numericCols[i]!;
      const b = numericCols[j]!;
      const { r, n: shared } = pairwisePearson(numeric.get(a)!, numeric.get(b)!);
      if (shared < 8) continue;
      pairs.push({ varA: a, varB: b, r });
    }
  }
  pairs.sort((a, b) => Math.abs(b.r) - Math.abs(a.r));
  const topCorrelations = pairs.slice(0, 8);
  const moreCorrelations = pairs.slice(0, 30);

  const spotlightKpis = buildSpotlightKpis(dataset, continuousSummaries, categoricalBreakdowns);

  return {
    overview: {
      rowCount: n,
      columnCount: columns.length,
      continuousCount: continuous.length,
      categoricalCount: categorical.length,
      completenessPct,
      dictionaryEntries: dataset.dictionary.length,
    },
    missingness,
    typeMix: [
      { type: "Continuous", count: continuous.length },
      { type: "Categorical", count: categorical.length },
    ],
    domains,
    continuousSummaries,
    categoricalBreakdowns,
    topCorrelations,
    moreCorrelations,
    spotlightKpis,
  };
}

export function buildSpotlightKpis(
  dataset: Dataset,
  continuous: ContinuousSummary[],
  categorical: CategoricalBreakdown[],
): { label: string; value: string; sub: string }[] {
  const kpis: { label: string; value: string; sub: string }[] = [];

  const age = continuous.find((c) => /age/i.test(c.variable));
  if (age && age.n > 0) {
    kpis.push({
      label: "Age (mean ± SD)",
      value: `${fmtNum(age.mean, 1)} ± ${fmtNum(age.sd, 1)}`,
      sub: age.basis === "patients" ? `${age.variable}, per patient` : age.variable,
    });
  }

  const topCat = categorical[0];
  if (topCat && topCat.categories[0]) {
    const top = topCat.categories[0];
    kpis.push({
      label: `Top ${topCat.label}`,
      value: `${top.value}`,
      sub: `${fmtNum(top.pct, 1)}% of ${topCat.basis === "patients" ? "patients" : topCat.basis === "days" ? "ICU days" : "cohort"}`,
    });
  }

  const topCont = continuous.find((c) => c.n > 0);
  if (topCont) {
    kpis.push({
      label: `${topCont.label} median`,
      value: fmtNum(topCont.median, 1),
      sub: `[${fmtNum(topCont.min, 1)}, ${fmtNum(topCont.max, 1)}]`,
    });
  }

  kpis.push({
    label: "Dictionary vars",
    value: String(dataset.dictionary.length),
    sub: dataset.dictionaryFileName || "codebook",
  });

  while (kpis.length < 4) {
    kpis.push({ label: "—", value: "—", sub: "" });
  }
  return kpis.slice(0, 4);
}

export function scatterSample(
  dataset: Dataset,
  varA: string,
  varB: string,
  maxPoints = 200,
): { x: number; y: number }[] {
  const points: { x: number; y: number }[] = [];
  for (const r of dataset.rows) {
    const x = Number(r[varA]);
    const y = Number(r[varB]);
    if (Number.isFinite(x) && Number.isFinite(y)) {
      points.push({ x, y });
    }
  }
  if (points.length <= maxPoints) return points;
  const step = Math.ceil(points.length / maxPoints);
  return points.filter((_, i) => i % step === 0);
}

export interface CorrelationMatrix {
  variables: string[];
  /** [xIndex, yIndex, r] cells, r in [-1, 1]. */
  cells: [number, number, number][];
}

/** Pairwise Pearson r for the continuous variables that appear in the strongest pairs. */
export function correlationMatrix(
  dataset: Dataset,
  pairs: CorrelationPair[],
  maxVars = 8,
): CorrelationMatrix {
  const variables: string[] = [];
  for (const p of pairs) {
    for (const v of [p.varA, p.varB]) {
      if (!variables.includes(v) && variables.length < maxVars) variables.push(v);
    }
  }
  const cells: [number, number, number][] = [];
  const columns = variables.map((v) => numericColumn(dataset.rows, v));
  const r = new Map<string, number>();
  for (let i = 0; i < variables.length; i++) {
    for (let j = i + 1; j < variables.length; j++) {
      const { r: value, n } = pairwisePearson(columns[i]!, columns[j]!);
      r.set(`${i},${j}`, n >= 8 ? value : 0);
    }
  }
  variables.forEach((_a, i) => {
    variables.forEach((_b, j) => {
      cells.push([i, j, i === j ? 1 : (r.get(i < j ? `${i},${j}` : `${j},${i}`) ?? 0)]);
    });
  });
  return { variables, cells };
}
