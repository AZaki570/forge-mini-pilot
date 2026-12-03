import { drain } from "./heavyCompute";
import { numericColumn } from "./datasetInsights";
import type { EChartsOption } from "echarts";
import {
  CHART_COLORS,
  CHART_FONT,
  CHART_GRID,
  CHART_INK,
  CHART_MUTED,
  formatNumber,
} from "./chartTheme";
import type { Dataset, DatasetRecord } from "./types";

export type AutoChartKind =
  | "group-comparison"
  | "rate"
  | "trend"
  | "composition"
  | "age-band"
  | "by-day"
  | "missing-pattern";

export interface AutoChartSpec {
  id: string;
  kind: AutoChartKind;
  title: string;
  /** One computed sentence saying what the chart shows. */
  takeaway: string;
  /** How to read this chart type. */
  howToRead: string;
  /** Higher = more worth showing. Used for ranking only. */
  score: number;
  /** Columns the chart uses. */
  columns: string[];
  /** Grouping column, so the page can avoid showing the same split over and over. */
  group?: string;
  height: number;
  option: EChartsOption;
}

const ID_LIKE = /(^|_)(id|uuid|mrn|key|index)$|^(id|mrn)_/i;
const MAX_GROUPS = 8;
const MIN_GROUP_N = 5;

const readable = (v: string) => v.replace(/_/g, " ");
const isBlank = (v: unknown) => v === "" || v === null || v === undefined;

function quantile(sorted: number[], p: number): number {
  if (sorted.length === 0) return NaN;
  const idx = (sorted.length - 1) * p;
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  return sorted[lo]! + (sorted[hi]! - sorted[lo]!) * (idx - lo);
}

interface ColumnFacts {
  name: string;
  kind: "continuous" | "categorical";
  isBinary: boolean;
  /** Distinct values and counts. Numeric columns stop adding new values past 200, since only "many" matters. */
  values: Map<string, number>;
  numericN: number;
  /** Rows with a value. */
  filled: number;
}

/** Profile every column once: type, binary-ness, distinct values. */
function profileColumns(dataset: Dataset): ColumnFacts[] {
  return dataset.columns.map((c) => {
    const values = new Map<string, number>();
    let numericN = 0;
    let filled = 0;
    const capped = c.kind === "continuous";
    for (const row of dataset.rows) {
      const v = row[c.name];
      if (isBlank(v)) continue;
      filled++;
      // A numeric column with over 200 distinct values only needs "many": skip the string keys from here on.
      if (capped && values.size > 200) {
        if (typeof v === "number" ? Number.isFinite(v) : Number.isFinite(Number(v))) numericN++;
        continue;
      }
      const key = String(v);
      const seen = values.get(key);
      if (seen !== undefined) values.set(key, seen + 1);
      else if (!capped || values.size <= 200) values.set(key, 1);
      if (Number.isFinite(Number(v))) numericN++;
    }
    const keys = [...values.keys()].map((k) => k.toLowerCase());
    const binaryNumeric = c.kind === "continuous" && keys.length <= 2 && keys.every((k) => k === "0" || k === "1");
    const binaryText =
      c.kind === "categorical" &&
      keys.length === 2 &&
      keys.every((k) => ["yes", "no", "true", "false", "y", "n"].includes(k));
    return { name: c.name, kind: c.kind, isBinary: binaryNumeric || binaryText, values, numericN, filled };
  });
}

const isPositive = (v: unknown) => {
  const s = String(v).toLowerCase();
  return s === "1" || s === "yes" || s === "true" || s === "y";
};

const TOOLTIP = {
  backgroundColor: "#ffffff",
  borderColor: "#e6e4eb",
  borderWidth: 1,
  padding: [8, 12],
  textStyle: { color: CHART_INK, fontSize: 12, fontFamily: CHART_FONT },
  extraCssText: "box-shadow:0 8px 24px rgba(17,24,39,.12);border-radius:8px;",
};
const base = {
  animation: true,
  animationDuration: 500,
  animationEasing: "cubicOut" as const,
  aria: { enabled: true },
  color: CHART_COLORS,
  textStyle: { fontFamily: CHART_FONT, color: CHART_MUTED },
};
const catAxis = (data: string[], wrap = false) => ({
  type: "category" as const,
  data,
  axisLabel: wrap
    ? { fontSize: 12, color: CHART_INK, interval: 0, width: 78, overflow: "break" as const, lineHeight: 14 }
    : { fontSize: 12, color: CHART_INK, interval: 0, width: 110, overflow: "truncate" as const },
  axisTick: { show: false },
  axisLine: { lineStyle: { color: "#cfc9df" } },
});
const valAxis = (name?: string, fmt?: (v: number) => string) => ({
  type: "value" as const,
  name,
  nameLocation: "end" as const,
  nameTextStyle: { color: CHART_MUTED, fontSize: 12, align: "left" as const },
  scale: true,
  axisLabel: { fontSize: 12, color: CHART_MUTED, formatter: fmt ?? ((v: number) => formatNumber(v)) },
  axisLine: { show: false },
  axisTick: { show: false },
  splitLine: { lineStyle: { color: CHART_GRID } },
});

/* ---------- 1. Group comparison (box plots) ---------- */

function groupComparisons(dataset: Dataset, facts: ColumnFacts[]): AutoChartSpec[] {
  const measures = facts.filter(
    (f) => f.kind === "continuous" && !f.isBinary && !ID_LIKE.test(f.name) && f.numericN >= 30 && f.values.size > 6,
  );
  const groupers = facts.filter(
    (f) =>
      f.kind === "categorical" && !f.isBinary && !ID_LIKE.test(f.name) &&
      f.values.size >= 2 && f.values.size <= MAX_GROUPS,
  );
  const candidates: { measure: string; group: string; eta: number; groups: Map<string, number[]> }[] = [];

  // Score every pair from running sums (no arrays); only the few that get drawn collect their values below.
  const numbers = new Map<string, Float64Array>();
  for (const m of measures) numbers.set(m.name, numericColumn(dataset.rows, m.name));
  const scored: { measure: string; group: string; eta: number }[] = [];
  for (const g of groupers) {
    const codes = new Map<string, number>();
    const code = new Int32Array(dataset.rows.length).fill(-1);
    for (let i = 0; i < dataset.rows.length; i++) {
      const gv = dataset.rows[i]![g.name];
      if (isBlank(gv)) continue;
      const key = String(gv);
      let k = codes.get(key);
      if (k === undefined) {
        k = codes.size;
        codes.set(key, k);
      }
      code[i] = k;
    }
    const K = codes.size;
    for (const m of measures) {
      const y = numbers.get(m.name)!;
      const n = new Float64Array(K);
      const sum = new Float64Array(K);
      let total = 0;
      let totalN = 0;
      for (let i = 0; i < y.length; i++) {
        const c = code[i]!;
        const v = y[i]!;
        if (c < 0 || v !== v) continue;
        n[c]!++;
        sum[c]! += v;
      }
      const keep: number[] = [];
      for (let k = 0; k < K; k++) {
        if (n[k]! >= MIN_GROUP_N) {
          keep.push(k);
          total += sum[k]!;
          totalN += n[k]!;
        }
      }
      if (keep.length < 2) continue;
      const mean = total / totalN;
      let ssb = 0;
      for (const k of keep) ssb += n[k]! * (sum[k]! / n[k]! - mean) ** 2;
      let sst = 0;
      const live = new Uint8Array(K);
      for (const k of keep) live[k] = 1;
      for (let i = 0; i < y.length; i++) {
        const c = code[i]!;
        const v = y[i]!;
        if (c < 0 || v !== v || !live[c]) continue;
        sst += (v - mean) ** 2;
      }
      if (sst === 0) continue;
      scored.push({ measure: m.name, group: g.name, eta: ssb / sst });
    }
  }
  const collect = (measure: string, group: string) => {
    const groups = new Map<string, number[]>();
    for (const row of dataset.rows) {
      if (isBlank(row[group]) || isBlank(row[measure])) continue;
      const v = Number(row[measure]);
      if (!Number.isFinite(v)) continue;
      const key = String(row[group]);
      const arr = groups.get(key) ?? [];
      arr.push(v);
      groups.set(key, arr);
    }
    for (const [k, arr] of groups) if (arr.length < MIN_GROUP_N) groups.delete(k);
    return groups;
  };
  // Same ranking and selection as before, then fetch the values for the winners only.
  scored.sort((a, b) => b.eta - a.eta);
  {
    const usedM = new Set<string>();
    const useG = new Map<string, number>();
    for (const c of scored) {
      if (c.eta < 0.02) break;
      if (usedM.has(c.measure) || (useG.get(c.group) ?? 0) >= 2) continue;
      usedM.add(c.measure);
      useG.set(c.group, (useG.get(c.group) ?? 0) + 1);
      candidates.push({ ...c, groups: collect(c.measure, c.group) });
      if (candidates.length === 3) break;
    }
  }

  candidates.sort((a, b) => b.eta - a.eta);
  const usedMeasures = new Set<string>();
  const groupUse = new Map<string, number>();
  const picked: typeof candidates = [];
  for (const c of candidates) {
    if (c.eta < 0.02) break;
    if (usedMeasures.has(c.measure) || (groupUse.get(c.group) ?? 0) >= 2) continue;
    picked.push(c);
    usedMeasures.add(c.measure);
    groupUse.set(c.group, (groupUse.get(c.group) ?? 0) + 1);
    if (picked.length === 3) break;
  }

  return picked.map((c) => {
    const entries = [...c.groups.entries()]
      .map(([name, arr]) => ({ name, arr: [...arr].sort((a, b) => a - b) }))
      .sort((a, b) => quantile(b.arr, 0.5) - quantile(a.arr, 0.5));
    const boxes: number[][] = [];
    const outliers: [number, number][] = [];
    entries.forEach((e, gi) => {
      const q1 = quantile(e.arr, 0.25);
      const q3 = quantile(e.arr, 0.75);
      const iqr = q3 - q1;
      const lo = q1 - 1.5 * iqr;
      const hi = q3 + 1.5 * iqr;
      const inside = e.arr.filter((v) => v >= lo && v <= hi);
      boxes.push([inside[0] ?? e.arr[0]!, q1, quantile(e.arr, 0.5), q3, inside[inside.length - 1] ?? e.arr[e.arr.length - 1]!]);
      e.arr.filter((v) => v < lo || v > hi).slice(0, 40).forEach((v) => outliers.push([gi, v]));
    });
    const top = entries[0]!;
    const bottom = entries[entries.length - 1]!;
    const strength = c.eta >= 0.14 ? "a large" : c.eta >= 0.06 ? "a moderate" : "a small";
    const mName = readable(c.measure);
    const gName = readable(c.group);
    return {
      id: `cmp-${c.measure}-${c.group}`,
      columns: [c.measure, c.group],
      kind: "group-comparison" as const,
      title: `Does ${mName} differ by ${gName}?`,
      takeaway: `Median ${mName} is highest for ${top.name} (${formatNumber(quantile(top.arr, 0.5))}) and lowest for ${bottom.name} (${formatNumber(quantile(bottom.arr, 0.5))}). ${gName} accounts for ${strength} share of the variation (${formatNumber(c.eta * 100)}%).`,
      howToRead: "Each box spans the middle half of patients in that group. The line inside is the median. Whiskers reach typical extremes, and dots are unusual values.",
      score: c.eta,
      group: c.group,
      height: 300,
      option: {
        ...base,
        tooltip: {
          ...TOOLTIP,
          trigger: "item",
          formatter: (p: unknown) => {
            const item = p as { seriesType: string; dataIndex: number; value: number[] };
            if (item.seriesType !== "boxplot") return `${formatNumber(item.value[1])}`;
            const v = item.value;
            const e = entries[item.dataIndex]!;
            return `${e.name} (n ${e.arr.length})<br/>Highest ${formatNumber(v[5]!)}<br/>Upper quarter ${formatNumber(v[4]!)}<br/>Median ${formatNumber(v[3]!)}<br/>Lower quarter ${formatNumber(v[2]!)}<br/>Lowest ${formatNumber(v[1]!)}`;
          },
        },
        grid: { top: 28, right: 16, bottom: entries.length > 3 ? 44 : 28, left: 8, containLabel: true },
        xAxis: catAxis(entries.map((e) => e.name), entries.length > 3),
        yAxis: valAxis(mName),
        series: [
          {
            type: "boxplot",
            data: boxes,
            boxWidth: [12, 44],
            itemStyle: { color: "#d6e6fa", borderColor: "#2a78d6", borderWidth: 1.5 },
          },
          {
            type: "scatter",
            data: outliers,
            symbolSize: 5,
            itemStyle: { color: "#2a78d6", opacity: 0.4 },
            tooltip: { show: false },
          },
        ],
      } as EChartsOption,
    };
  });
}

/* ---------- 2. Rate of a yes/no outcome by group ---------- */

interface RateRow {
  name: string;
  n: number;
  rate: number;
}

/** Horizontal bars of a rate per group, with a dashed line at the overall rate. */
function rateOption(rows: RateRow[], overall: number, unit: string): EChartsOption {
  return {
    ...base,
    tooltip: {
      ...TOOLTIP,
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params: unknown) => {
        const p = (params as { dataIndex: number }[])[0]!;
        const r = rows[p.dataIndex]!;
        return `${r.name}<br/>${formatNumber(r.rate * 100)}% (${Math.round(r.rate * r.n)} of ${r.n})`;
      },
    },
    grid: { top: 8, right: 56, bottom: 28, left: 8, containLabel: true },
    xAxis: { ...valAxis(undefined, (v) => `${formatNumber(v)}%`), name: unit, scale: false, min: 0 },
    yAxis: { ...catAxis(rows.map((r) => r.name)), inverse: true },
    series: [
      {
        type: "bar",
        barMaxWidth: 24,
        data: rows.map((r) => ({ value: Number((r.rate * 100).toFixed(2)), itemStyle: { color: "#2a78d6", borderRadius: [0, 4, 4, 0] } })),
        label: { show: true, position: "right", fontSize: 12, color: CHART_INK, formatter: (p: { value?: unknown }) => `${formatNumber(Number(p.value))}%` },
        markLine: {
          silent: true,
          symbol: "none",
          lineStyle: { color: "#5091cd", type: "dashed", width: 2 },
          label: { show: false },
          data: [{ xAxis: Number((overall * 100).toFixed(2)) }],
        },
      },
    ],
  } as EChartsOption;
}

function outcomeRates(dataset: Dataset, facts: ColumnFacts[]): AutoChartSpec[] {
  const flags = facts.filter((f) => f.isBinary && !ID_LIKE.test(f.name));
  const groupers = facts.filter(
    (f) => f.kind === "categorical" && !f.isBinary && !ID_LIKE.test(f.name) && f.values.size >= 2 && f.values.size <= MAX_GROUPS,
  );
  const cands: { flag: string; group: string; spread: number; rows: { name: string; n: number; rate: number }[]; overall: number }[] = [];

  for (const flag of flags) {
    let pos = 0;
    let tot = 0;
    for (const row of dataset.rows) {
      if (isBlank(row[flag.name])) continue;
      tot++;
      if (isPositive(row[flag.name])) pos++;
    }
    const overall = tot ? pos / tot : 0;
    if (tot < 30 || overall < 0.02 || overall > 0.98) continue;
    for (const g of groupers) {
      const acc = new Map<string, { n: number; pos: number }>();
      for (const row of dataset.rows) {
        if (isBlank(row[flag.name]) || isBlank(row[g.name])) continue;
        const k = String(row[g.name]);
        const a = acc.get(k) ?? { n: 0, pos: 0 };
        a.n++;
        if (isPositive(row[flag.name])) a.pos++;
        acc.set(k, a);
      }
      const rows = [...acc.entries()]
        .filter(([, a]) => a.n >= 10)
        .map(([name, a]) => ({ name, n: a.n, rate: a.pos / a.n }))
        .sort((a, b) => b.rate - a.rate);
      if (rows.length < 2) continue;
      // A group that is always yes while another is never yes means the two columns describe the same thing.
      if (rows[0]!.rate >= 0.98 && rows[rows.length - 1]!.rate <= 0.02) continue;
      cands.push({ flag: flag.name, group: g.name, spread: rows[0]!.rate - rows[rows.length - 1]!.rate, rows, overall });
    }
  }

  cands.sort((a, b) => b.spread - a.spread);
  const used = new Set<string>();
  const out: AutoChartSpec[] = [];
  for (const c of cands) {
    if (c.spread < 0.05 || used.has(c.flag)) continue;
    used.add(c.flag);
    const top = c.rows[0]!;
    const bottom = c.rows[c.rows.length - 1]!;
    const fName = readable(c.flag);
    const gName = readable(c.group);
    out.push({
      id: `rate-${c.flag}-${c.group}`,
      columns: [c.flag, c.group],
      kind: "rate",
      title: `How often does ${fName} happen, by ${gName}?`,
      takeaway: `${top.name} has the highest rate (${formatNumber(top.rate * 100)}%) and ${bottom.name} the lowest (${formatNumber(bottom.rate * 100)}%), against ${formatNumber(c.overall * 100)}% overall. Groups with fewer than 10 records are left out.`,
      howToRead: "Each bar is the share of patients in that group where the answer is yes. The dashed line is the rate for everyone.",
      score: c.spread,
      group: c.group,
      height: Math.max(200, c.rows.length * 34 + 56),
      option: rateOption(c.rows, c.overall, "% yes"),
    });
    if (out.length === 3) break;
  }
  return out;
}

/* ---------- 3. Activity over time ---------- */

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})/;

function activityOverTime(dataset: Dataset, facts: ColumnFacts[]): AutoChartSpec[] {
  let best: { name: string; distinct: number } | null = null;
  for (const f of facts) {
    if (ID_LIKE.test(f.name) || f.values.size < 6) continue;
    const keys = [...f.values.keys()];
    const iso = keys.filter((k) => ISO_DATE.test(k)).length;
    if (iso / keys.length < 0.95) continue;
    if (!best || f.values.size > best.distinct) best = { name: f.name, distinct: f.values.size };
  }
  if (!best) return [];

  const dated: { t: number; row: DatasetRecord }[] = [];
  for (const row of dataset.rows) {
    const raw = row[best.name];
    const m = typeof raw === "string" ? ISO_DATE.exec(raw) : null;
    if (!m) continue;
    dated.push({ t: Date.UTC(+m[1]!, +m[2]! - 1, +m[3]!), row });
  }
  if (dated.length < 30) return [];
  const min = Math.min(...dated.map((d) => d.t));
  const max = Math.max(...dated.map((d) => d.t));
  const days = (max - min) / 86_400_000;
  if (days < 7) return [];

  const unit = days > 120 ? "month" : days > 30 ? "week" : "day";
  const keyOf = (t: number) => {
    const d = new Date(t);
    if (unit === "month") return d.toISOString().slice(0, 7);
    if (unit === "week") {
      const monday = new Date(t - ((d.getUTCDay() + 6) % 7) * 86_400_000);
      return monday.toISOString().slice(0, 10);
    }
    return d.toISOString().slice(0, 10);
  };
  const counts = new Map<string, number>();
  for (const d of dated) counts.set(keyOf(d.t), (counts.get(keyOf(d.t)) ?? 0) + 1);
  const periods = [...counts.keys()].sort();
  if (periods.length < 4) return [];
  const series = periods.map((p) => counts.get(p)!);
  const peakIdx = series.indexOf(Math.max(...series));
  const lowIdx = series.indexOf(Math.min(...series));
  const dName = readable(best.name);

  return [
    {
      id: `trend-${best.name}`,
      columns: [best.name],
      kind: "trend",
      title: `How do records change over time?`,
      takeaway: `Records per ${unit} by ${dName}: busiest ${periods[peakIdx]} (${series[peakIdx]}), quietest ${periods[lowIdx]} (${series[lowIdx]}). The first and last ${unit} may be partial.`,
      howToRead: `Each point is the number of records dated in that ${unit}. Rising means more activity, falling means less.`,
      score: 0.05,
      height: 260,
      option: {
        ...base,
        tooltip: { ...TOOLTIP, trigger: "axis", valueFormatter: (v) => `${formatNumber(Number(v))} records` },
        grid: { top: 28, right: 16, bottom: 28, left: 8, containLabel: true },
        xAxis: { ...catAxis(periods), axisLabel: { fontSize: 12, color: CHART_MUTED, hideOverlap: true } },
        yAxis: { ...valAxis("Records"), scale: false, min: 0 },
        series: [
          {
            type: "line",
            smooth: 0.2,
            showSymbol: periods.length <= 24,
            symbolSize: 7,
            data: series,
            lineStyle: { color: "#2a78d6", width: 3 },
            itemStyle: { color: "#2a78d6", borderColor: "#fff", borderWidth: 2 },
            areaStyle: { color: "#2a78d6", opacity: 0.1 },
          },
        ],
      } as EChartsOption,
    },
  ];
}

/* ---------- 4. Composition: one category split by another (100% stacked) ---------- */

function compositions(dataset: Dataset, facts: ColumnFacts[]): AutoChartSpec[] {
  const cats = facts.filter(
    (f) => f.kind === "categorical" && !f.isBinary && !ID_LIKE.test(f.name) && f.values.size >= 2 && f.values.size <= 6,
  );
  const cands: { rowCol: string; colCol: string; v: number; rows: string[]; cols: string[]; table: number[][]; rowTotals: number[] }[] = [];
  for (let i = 0; i < cats.length; i++) {
    for (let j = 0; j < cats.length; j++) {
      if (i === j) continue;
      const r = cats[i]!;
      const c = cats[j]!;
      const counts = new Map<string, Map<string, number>>();
      for (const row of dataset.rows) {
        if (isBlank(row[r.name]) || isBlank(row[c.name])) continue;
        const rk = String(row[r.name]);
        const ck = String(row[c.name]);
        const m = counts.get(rk) ?? new Map<string, number>();
        m.set(ck, (m.get(ck) ?? 0) + 1);
        counts.set(rk, m);
      }
      const rows = [...counts.keys()].filter((k) => [...counts.get(k)!.values()].reduce((a, b) => a + b, 0) >= 10);
      const cols = [...c.values.keys()];
      if (rows.length < 2 || cols.length < 2) continue;
      const table = rows.map((rk) => cols.map((ck) => counts.get(rk)!.get(ck) ?? 0));
      const rowTotals = table.map((t) => t.reduce((a, b) => a + b, 0));
      const colTotals = cols.map((_, ci) => table.reduce((a, t) => a + t[ci]!, 0));
      const total = rowTotals.reduce((a, b) => a + b, 0);
      if (total < 50) continue;
      let chi = 0;
      table.forEach((t, ri) =>
        t.forEach((o, ci) => {
          const e = (rowTotals[ri]! * colTotals[ci]!) / total;
          if (e > 0) chi += (o - e) ** 2 / e;
        }),
      );
      const v = Math.sqrt(chi / (total * Math.min(rows.length - 1, cols.length - 1)));
      cands.push({ rowCol: r.name, colCol: c.name, v, rows, cols, table, rowTotals });
    }
  }
  cands.sort((a, b) => b.v - a.v);
  const usedCols = new Set<string>();
  const out: AutoChartSpec[] = [];
  for (const c of cands) {
    if (c.v < 0.12 || c.v >= 0.95) continue;
    if (usedCols.has(c.rowCol) || usedCols.has(c.colCol)) continue;
    usedCols.add(c.rowCol);
    usedCols.add(c.colCol);
    // Level of the stacked column whose share differs most between rows.
    let best = { ci: 0, hi: 0, lo: 0, hiRow: 0, loRow: 0, spread: -1 };
    c.cols.forEach((_, ci) => {
      const shares = c.table.map((t, ri) => t[ci]! / c.rowTotals[ri]!);
      const hi = Math.max(...shares);
      const lo = Math.min(...shares);
      if (hi - lo > best.spread) best = { ci, hi, lo, hiRow: shares.indexOf(hi), loRow: shares.indexOf(lo), spread: hi - lo };
    });
    const rName = readable(c.rowCol);
    const cName = readable(c.colCol);
    out.push({
      id: `mix-${c.rowCol}-${c.colCol}`,
      columns: [c.rowCol, c.colCol],
      kind: "composition",
      title: `What is the ${cName} mix within each ${rName}?`,
      takeaway: `${c.cols[best.ci]} makes up ${formatNumber(best.hi * 100)}% of ${c.rows[best.hiRow]} but ${formatNumber(best.lo * 100)}% of ${c.rows[best.loRow]}, the biggest gap among the ${cName} groups.`,
      howToRead: `Each bar is one ${rName} group scaled to 100%. Colored segments show how that group divides by ${cName}. Compare segment sizes between bars.`,
      score: c.v,
      group: c.rowCol,
      height: Math.max(220, c.rows.length * 40 + 90),
      option: {
        ...base,
        tooltip: {
          ...TOOLTIP,
          trigger: "item",
          formatter: (p: unknown) => {
            const it = p as { seriesName: string; dataIndex: number };
            const ci = c.cols.indexOf(it.seriesName);
            const ri = it.dataIndex;
            const n = c.table[ri]![ci]!;
            return `${c.rows[ri]}, ${it.seriesName}<br/>${formatNumber((n / c.rowTotals[ri]!) * 100)}% (${n} of ${c.rowTotals[ri]})`;
          },
        },
        legend: { top: 0, icon: "circle", itemWidth: 8, itemHeight: 8, textStyle: { fontSize: 12, color: CHART_INK } },
        grid: { top: 36, right: 16, bottom: 8, left: 8, containLabel: true },
        xAxis: { ...valAxis(undefined, (v) => `${v}%`), scale: false, min: 0, max: 100 },
        yAxis: { ...catAxis(c.rows), inverse: true },
        series: c.cols.map((col, ci) => ({
          name: col,
          type: "bar" as const,
          stack: "mix",
          barMaxWidth: 30,
          itemStyle: { color: CHART_COLORS[ci % CHART_COLORS.length], borderColor: "#fff", borderWidth: 1 },
          label: {
            show: true,
            fontSize: 11,
            color: "#fff",
            formatter: (p: { dataIndex: number }) => {
              const share = (c.table[p.dataIndex]![ci]! / c.rowTotals[p.dataIndex]!) * 100;
              return share >= 9 ? `${Math.round(share)}%` : "";
            },
          },
          data: c.table.map((t, ri) => Number(((t[ci]! / c.rowTotals[ri]!) * 100).toFixed(2))),
        })),
      } as EChartsOption,
    });
    if (out.length === 2) break;
  }
  return out;
}

/* ---------- 5. Outcome rate by age band ---------- */

function ageBandOutcomes(dataset: Dataset, facts: ColumnFacts[]): AutoChartSpec[] {
  const age = facts.find((f) => f.kind === "continuous" && /(^|_)age(_|$)/i.test(f.name) && f.numericN >= 30);
  if (!age) return [];
  const flags = facts.filter((f) => f.isBinary && !ID_LIKE.test(f.name));
  const cands: { flag: string; rows: RateRow[]; overall: number; spread: number }[] = [];
  for (const flag of flags) {
    const acc = new Map<number, { n: number; pos: number }>();
    let pos = 0;
    let tot = 0;
    for (const row of dataset.rows) {
      const a = Number(row[age.name]);
      if (isBlank(row[flag.name]) || isBlank(row[age.name]) || !Number.isFinite(a)) continue;
      const band = Math.floor(a / 10) * 10;
      const cell = acc.get(band) ?? { n: 0, pos: 0 };
      cell.n++;
      tot++;
      if (isPositive(row[flag.name])) {
        cell.pos++;
        pos++;
      }
      acc.set(band, cell);
    }
    const overall = tot ? pos / tot : 0;
    if (tot < 50 || overall < 0.02 || overall > 0.98) continue;
    const rows = [...acc.entries()]
      .filter(([, v]) => v.n >= 10)
      .sort((x, y) => x[0] - y[0])
      .map(([band, v]) => ({ name: `${band} to ${band + 9}`, n: v.n, rate: v.pos / v.n }));
    if (rows.length < 3) continue;
    const rates = rows.map((r) => r.rate);
    cands.push({ flag: flag.name, rows, overall, spread: Math.max(...rates) - Math.min(...rates) });
  }
  cands.sort((a, b) => b.spread - a.spread);
  return cands
    .filter((c) => c.spread >= 0.08)
    .slice(0, 1)
    .map((c) => {
      const top = [...c.rows].sort((a, b) => b.rate - a.rate)[0]!;
      const low = [...c.rows].sort((a, b) => a.rate - b.rate)[0]!;
      const fName = readable(c.flag);
      return {
        id: `age-${c.flag}`,
        columns: [c.flag, age.name],
        kind: "age-band" as const,
        title: `How does ${fName} vary with age?`,
        takeaway: `The rate is highest at ages ${top.name} (${formatNumber(top.rate * 100)}%) and lowest at ${low.name} (${formatNumber(low.rate * 100)}%), against ${formatNumber(c.overall * 100)}% overall. Age bands with fewer than 10 records are left out.`,
        howToRead: "Each bar is one ten-year age band, youngest at the top. Longer bars mean a higher share of yes. The dashed line is the rate for everyone.",
        score: c.spread,
        height: Math.max(220, c.rows.length * 34 + 56),
        option: rateOption(c.rows, c.overall, "% yes"),
      };
    });
}

/* ---------- 6. Measure across day of stay ---------- */

function measureByDay(dataset: Dataset, facts: ColumnFacts[]): AutoChartSpec[] {
  const dayCol = facts.find(
    (f) => f.kind === "continuous" && /(^|_)(icu_)?day(s)?$|day_of_stay|hospital_day/i.test(f.name) && !/length|los/i.test(f.name) && f.values.size >= 4 && f.values.size <= 60,
  );
  if (!dayCol) return [];
  const measures = facts.filter(
    (f) => f.kind === "continuous" && !f.isBinary && !ID_LIKE.test(f.name) && f.name !== dayCol.name && !/(^|_)age(_|$)/i.test(f.name) && !/length|duration|(^|_)los(_|$)|stay_days/i.test(f.name) && f.numericN >= 50 && f.values.size > 6,
  );
  const cands: { measure: string; days: number[]; means: number[]; ns: number[]; strength: number }[] = [];
  for (const m of measures) {
    const acc = new Map<number, { n: number; sum: number }>();
    for (const row of dataset.rows) {
      const d = Number(row[dayCol.name]);
      const v = Number(row[m.name]);
      if (isBlank(row[m.name]) || isBlank(row[dayCol.name]) || !Number.isFinite(d) || !Number.isFinite(v)) continue;
      const cell = acc.get(d) ?? { n: 0, sum: 0 };
      cell.n++;
      cell.sum += v;
      acc.set(d, cell);
    }
    const days = [...acc.keys()].filter((d) => acc.get(d)!.n >= 10).sort((a, b) => a - b);
    if (days.length < 4) continue;
    const means = days.map((d) => acc.get(d)!.sum / acc.get(d)!.n);
    const ns = days.map((d) => acc.get(d)!.n);
    // Correlation of day with the daily mean: a clean upward or downward drift scores high.
    const md = days.reduce((a, b) => a + b, 0) / days.length;
    const mm = means.reduce((a, b) => a + b, 0) / means.length;
    let num = 0;
    let dd = 0;
    let dm = 0;
    days.forEach((d, i) => {
      num += (d - md) * (means[i]! - mm);
      dd += (d - md) ** 2;
      dm += (means[i]! - mm) ** 2;
    });
    const r = dd && dm ? num / Math.sqrt(dd * dm) : 0;
    // Relative change so big-unit measures do not always win.
    const first = means[0]!;
    const last = means[means.length - 1]!;
    const rel = Math.abs(last - first) / (Math.abs(mm) || 1);
    cands.push({ measure: m.name, days, means, ns, strength: Math.abs(r) * Math.min(1, rel * 4) });
  }
  cands.sort((a, b) => b.strength - a.strength);
  return cands
    .filter((c) => c.strength >= 0.2)
    .slice(0, 1)
    .map((c) => {
      const first = c.means[0]!;
      const last = c.means[c.means.length - 1]!;
      const mName = readable(c.measure);
      const dName = readable(dayCol.name);
      return {
        id: `day-${c.measure}`,
        columns: [c.measure, dayCol.name],
        kind: "by-day" as const,
        title: `How does ${mName} change across ${dName}?`,
        takeaway: `The daily average moves from ${formatNumber(first)} on day ${c.days[0]} to ${formatNumber(last)} on day ${c.days[c.days.length - 1]}, ${last >= first ? "up" : "down"} ${formatNumber(Math.abs(((last - first) / (first || 1)) * 100))}%. Later days include fewer patients, so they move around more.`,
        howToRead: "Each point is the average across all patients still present on that day. A steady slope means the measure drifts as stays go on.",
        score: c.strength,
        height: 260,
        option: {
          ...base,
          tooltip: {
            ...TOOLTIP,
            trigger: "axis",
            formatter: (params: unknown) => {
              const p = (params as { dataIndex: number }[])[0]!;
              return `Day ${c.days[p.dataIndex]}<br/>Average ${formatNumber(c.means[p.dataIndex]!)} (n ${c.ns[p.dataIndex]})`;
            },
          },
          grid: { top: 28, right: 16, bottom: 28, left: 8, containLabel: true },
          xAxis: { ...catAxis(c.days.map((d) => String(d))), name: dName, nameLocation: "middle", nameGap: 28, nameTextStyle: { color: CHART_MUTED, fontSize: 12 } },
          yAxis: valAxis(`Average ${mName}`),
          series: [
            {
              type: "line",
              data: c.means.map((v) => Number(v.toFixed(3))),
              smooth: 0.15,
              symbolSize: 7,
              lineStyle: { color: "#2a78d6", width: 3 },
              itemStyle: { color: "#2a78d6", borderColor: "#fff", borderWidth: 2 },
            },
          ],
        } as EChartsOption,
      };
    });
}

/* ---------- 7. Is missingness different between groups? ---------- */

function missingnessPatterns(dataset: Dataset, facts: ColumnFacts[]): AutoChartSpec[] {
  const n = dataset.rows.length;
  const gappy = facts.filter((f) => {
    const filled = f.filled;
    const missing = 1 - filled / n;
    return missing >= 0.05 && missing <= 0.95 && !ID_LIKE.test(f.name);
  });
  const groupers = facts.filter(
    (f) => f.kind === "categorical" && !ID_LIKE.test(f.name) && f.values.size >= 2 && f.values.size <= MAX_GROUPS && ![...f.values.values()].some((c) => c === n),
  );
  const cands: { variable: string; group: string; rows: RateRow[]; overall: number; spread: number }[] = [];
  for (const v of gappy) {
    for (const g of groupers) {
      if (g.name === v.name) continue;
      const acc = new Map<string, { n: number; miss: number }>();
      let miss = 0;
      let tot = 0;
      for (const row of dataset.rows) {
        if (isBlank(row[g.name])) continue;
        const k = String(row[g.name]);
        const cell = acc.get(k) ?? { n: 0, miss: 0 };
        cell.n++;
        tot++;
        if (isBlank(row[v.name])) {
          cell.miss++;
          miss++;
        }
        acc.set(k, cell);
      }
      const rows = [...acc.entries()]
        .filter(([, cell]) => cell.n >= 20)
        .map(([name, cell]) => ({ name, n: cell.n, rate: cell.miss / cell.n }))
        .sort((a, b) => b.rate - a.rate);
      if (rows.length < 2) continue;
      cands.push({ variable: v.name, group: g.name, rows, overall: tot ? miss / tot : 0, spread: rows[0]!.rate - rows[rows.length - 1]!.rate });
    }
  }
  cands.sort((a, b) => b.spread - a.spread);
  return cands
    .filter((c) => c.spread >= 0.15)
    .slice(0, 1)
    .map((c) => {
      const top = c.rows[0]!;
      const low = c.rows[c.rows.length - 1]!;
      const vName = readable(c.variable);
      const gName = readable(c.group);
      return {
        id: `miss-${c.variable}-${c.group}`,
        columns: [c.variable, c.group],
        kind: "missing-pattern" as const,
        title: `Who is missing ${vName}?`,
        takeaway: `${formatNumber(top.rate * 100)}% of ${top.name} records have no ${vName}, against ${formatNumber(low.rate * 100)}% for ${low.name}. When gaps cluster in one group, averages for that variable may not represent everyone.`,
        howToRead: `Each bar is the share of records in that ${gName} group with no value recorded. The dashed line is the share for everyone.`,
        score: c.spread * 0.8,
        group: c.group,
        height: Math.max(200, c.rows.length * 34 + 56),
        option: rateOption(c.rows, c.overall, "% missing"),
      };
    });
}

/**
 * Choose charts from the dataset's own shape: group comparisons for numeric vs
 * categorical columns, outcome rates for yes/no columns, and activity over time
 * for date columns. Everything is computed locally and ranked by effect size,
 * so a different cohort yields a different set.
 */
/** The seven chart lanes for one dataset, each ranked best first. */
/** One builder per step, so a background run can yield between them (together they can take over a second). */
function* lanesFor(dataset: Dataset): Generator<void, AutoChartSpec[][]> {
  const facts = profileColumns(dataset);
  const lanes: AutoChartSpec[][] = [];
  for (const build of [outcomeRates, groupComparisons, activityOverTime, compositions, ageBandOutcomes, measureByDay, missingnessPatterns]) {
    yield;
    lanes.push(build(dataset, facts));
  }
  return lanes;
}

/**
 * Charts picked from the column types. When rows are ICU days, a chart that only involves patient-level columns
 * (age, sex, an outcome) is drawn from one row per patient so long stays do not count more; charts that involve a
 * daily measurement use the day rows.
 */
export function generateAutoCharts(dataset: Dataset, view?: PatientRows | null): AutoChartSpec[] {
  return drain(autoChartSteps(dataset, view));
}

type PatientRows = { dataset: Dataset; fixed: Set<string>; idColumn: string };

export function* autoChartSteps(dataset: Dataset, view?: PatientRows | null): Generator<void, AutoChartSpec[]> {
  if (dataset.rows.length < 30) return [];
  let lanes: AutoChartSpec[][];
  if (view && view.dataset.rows.length >= 30) {
    const allFixed = (spec: AutoChartSpec) => spec.columns.every((c) => view.fixed.has(c));
    const rowLanes = (yield* lanesFor(dataset)).map((lane) => lane.filter((spec) => !allFixed(spec)));
    const fixedOnly: Dataset = {
      ...view.dataset,
      columns: view.dataset.columns.filter((c) => view.fixed.has(c.name)),
    };
    const patientLanes = yield* lanesFor(fixedOnly);
    lanes = rowLanes.map((lane, i) => [...lane, ...(patientLanes[i] ?? [])]);
  } else {
    lanes = yield* lanesFor(dataset);
  }
  lanes = lanes.map((lane) => [...lane].sort((x, y) => y.score - x.score));
  // Round-robin across kinds so the first view mixes chart types instead of three box plots in a row.
  const out: AutoChartSpec[] = [];
  const groupUse = new Map<string, number>();
  for (let i = 0; lanes.some((l) => i < l.length); i++) {
    for (const lane of lanes) {
      const spec = lane[i];
      if (!spec) continue;
      // Don't slice the cohort by the same column more than twice; it reads as repetition.
      if (spec.group && (groupUse.get(spec.group) ?? 0) >= 2) continue;
      if (spec.group) groupUse.set(spec.group, (groupUse.get(spec.group) ?? 0) + 1);
      out.push(spec);
    }
  }
  return out;
}
