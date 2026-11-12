import { codebookForDataset } from "./codebook";
import { numericColumnValues } from "./datasetUtils";
import {
  calcMean,
  calcMedian,
  calcStdDev,
  fmtNum,
  pearsonCorrelation,
} from "./stats";
import type { ColumnMeta, Dataset, DatasetRecord } from "./types";

export interface DatasetOverview {
  rowCount: number;
  columnCount: number;
  continuousCount: number;
  categoricalCount: number;
  completenessPct: number;
  dictionaryEntries: number;
}

export interface MissingnessRow {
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
}

export interface CategoricalBreakdown {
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
  const s = new Set<string>();
  for (const r of rows) {
    const v = r[column];
    if (!isEmpty(v)) s.add(String(v));
  }
  return s.size;
}

function isHighCardinalityId(
  column: ColumnMeta,
  rows: DatasetRecord[],
): boolean {
  const n = rows.length;
  if (n === 0) return true;
  const uniques = uniqueNonMissing(rows, column.name);
  if (ID_NAME_HINTS.test(column.name) && uniques / n > 0.85) return true;
  return (
    column.kind === "categorical" && uniques > 24 && uniques / n > 0.9
  );
}

export function buildHistogram(
  values: number[],
  bins = 8,
): HistogramBin[] {
  if (values.length === 0) return [];
  const min = Math.min(...values);
  const max = Math.max(...values);
  if (min === max) {
    return [{ bin: fmtNum(min, 1), count: values.length }];
  }
  const width = (max - min) / bins;
  return Array.from({ length: bins }, (_, i) => {
    const lo = min + i * width;
    const hi = i === bins - 1 ? max : lo + width;
    const count = values.filter((v) =>
      i === bins - 1 ? v >= lo && v <= hi : v >= lo && v < hi,
    ).length;
    return {
      bin: `${fmtNum(lo, 0)}–${fmtNum(hi, 0)}`,
      count,
    };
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

  const continuousSummaries: ContinuousSummary[] = continuous
    .filter((c) => !isHighCardinalityId(c, rows))
    .map((c) => {
      let missing = 0;
      const values: number[] = [];
      for (const r of rows) {
        const v = r[c.name];
        if (isEmpty(v)) {
          missing++;
          continue;
        }
        const num = Number(v);
        if (Number.isFinite(num)) values.push(num);
        else missing++;
      }
      return {
        variable: c.name,
        label: labelFor(dataset, c.name),
        n: values.length,
        missingPct: n ? (missing / n) * 100 : 0,
        mean: calcMean(values),
        sd: calcStdDev(values),
        median: values.length ? calcMedian(values) : NaN,
        min: values.length ? Math.min(...values) : NaN,
        max: values.length ? Math.max(...values) : NaN,
        histogram: buildHistogram(values),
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

  const numericCols = continuous
    .map((c) => c.name)
    .filter((name) => numericColumnValues(rows, name).length >= 8);

  const pairs: CorrelationPair[] = [];
  for (let i = 0; i < numericCols.length; i++) {
    for (let j = i + 1; j < numericCols.length; j++) {
      const a = numericCols[i]!;
      const b = numericCols[j]!;
      const xs = rows.map((r) => Number(r[a]));
      const ys = rows.map((r) => Number(r[b]));
      const valid = xs
        .map((x, idx) => ({ x, y: ys[idx]! }))
        .filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y));
      if (valid.length < 8) continue;
      const { r } = pearsonCorrelation(
        valid.map((p) => p.x),
        valid.map((p) => p.y),
      );
      pairs.push({ varA: a, varB: b, r });
    }
  }
  pairs.sort((a, b) => Math.abs(b.r) - Math.abs(a.r));
  const topCorrelations = pairs.slice(0, 8);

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
    spotlightKpis,
  };
}

function buildSpotlightKpis(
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
      sub: age.variable,
    });
  }

  const topCat = categorical[0];
  if (topCat && topCat.categories[0]) {
    const top = topCat.categories[0];
    kpis.push({
      label: `Top ${topCat.label}`,
      value: `${top.value}`,
      sub: `${fmtNum(top.pct, 1)}% of cohort`,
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
  variables.forEach((a, i) => {
    variables.forEach((b, j) => {
      if (i === j) {
        cells.push([i, j, 1]);
        return;
      }
      const xs: number[] = [];
      const ys: number[] = [];
      for (const row of dataset.rows) {
        const x = Number(row[a]);
        const y = Number(row[b]);
        if (Number.isFinite(x) && Number.isFinite(y) && row[a] !== "" && row[b] !== "") {
          xs.push(x);
          ys.push(y);
        }
      }
      cells.push([i, j, xs.length >= 8 ? pearsonCorrelation(xs, ys).r : 0]);
    });
  });
  return { variables, cells };
}
