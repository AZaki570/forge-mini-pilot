import {
  calcCI95,
  calcMean,
  calcMedian,
  calcPercentile,
  calcSkewness,
  calcStdDev,
  fmtNum,
} from "./stats";
import type {
  CodebookEntry,
  Dataset,
  EmpiricalProfile,
} from "./types";

export function computeEmpiricalVariableProfile(
  dataset: Dataset,
  variable: string,
): EmpiricalProfile | null {
  const col = dataset.columns.find((c) => c.name === variable);
  if (!col) return null;

  const raw = dataset.rows.map((r) => r[variable]);
  const missing = raw.filter(
    (v) => v === "" || v === null || v === undefined,
  ).length;

  if (col.kind === "categorical") {
    const counts = new Map<string, number>();
    for (const v of raw) {
      if (v === "" || v === null || v === undefined) continue;
      const key = String(v);
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    const n = dataset.rows.length - missing;
    const categories = [...counts.entries()]
      .map(([value, count]) => ({
        value,
        count,
        pct: n ? (count / n) * 100 : 0,
      }))
      .sort((a, b) => b.count - a.count);
    return { kind: "categorical", n, missing, categories };
  }

  const values = raw
    .map((v) => Number(v))
    .filter((n) => Number.isFinite(n));
  const n = values.length;
  if (n === 0) {
    return { kind: "continuous", n: 0, missing };
  }

  const q1 = calcPercentile(values, 25);
  const q3 = calcPercentile(values, 75);
  const iqr = q3 - q1;
  const lower = q1 - 1.5 * iqr;
  const upper = q3 + 1.5 * iqr;
  const outlierCount = values.filter((v) => v < lower || v > upper).length;

  const min = Math.min(...values);
  const max = Math.max(...values);
  const bins = 6;
  const width = max === min ? 1 : (max - min) / bins;
  const histogram = Array.from({ length: bins }, (_, i) => {
    const lo = min + i * width;
    const hi = i === bins - 1 ? max : lo + width;
    const count = values.filter((v) =>
      i === bins - 1 ? v >= lo && v <= hi : v >= lo && v < hi,
    ).length;
    return {
      bin: `${fmtNum(lo, 1)}–${fmtNum(hi, 1)}`,
      count,
    };
  });

  return {
    kind: "continuous",
    n,
    missing,
    mean: calcMean(values),
    sd: calcStdDev(values),
    min,
    q1,
    median: calcMedian(values),
    q3,
    max,
    iqr,
    skewness: calcSkewness(values),
    ci95: calcCI95(values),
    outlierCount,
    histogram,
  };
}

export function codebookForDataset(dataset: Dataset): CodebookEntry[] {
  const byVar = new Map(dataset.dictionary.map((e) => [e.variable, e]));
  return dataset.columns.map((c) => {
    const base = byVar.get(c.name);
    if (base) return { ...base, kind: c.kind };
    return {
      variable: c.name,
      label: c.name.replace(/_/g, " "),
      cdiscDomain: "DM" as const,
      terminology: "Not in uploaded dictionary",
      unit: c.kind === "continuous" ? "numeric" : "—",
      referenceRange: "—",
      collectionMethod: "—",
      validationRule: "Add row to dictionary CSV",
      kind: c.kind,
    };
  });
}

export function exportCodebookCsv(
  dataset: Dataset,
  profiles: Map<string, EmpiricalProfile | null>,
): string {
  const entries = codebookForDataset(dataset);
  const header = [
    "variable",
    "label",
    "cdisc_domain",
    "terminology",
    "unit",
    "reference_range",
    "n",
    "mean",
    "sd",
    "median",
  ].join(",");
  const lines = entries.map((e) => {
    const p = profiles.get(e.variable);
    return [
      e.variable,
      e.label,
      e.cdiscDomain,
      `"${e.terminology}"`,
      e.unit,
      `"${e.referenceRange}"`,
      p?.n ?? "",
      p?.mean !== undefined ? fmtNum(p.mean) : "",
      p?.sd !== undefined ? fmtNum(p.sd) : "",
      p?.median !== undefined ? fmtNum(p.median) : "",
    ].join(",");
  });
  return [header, ...lines].join("\n");
}
