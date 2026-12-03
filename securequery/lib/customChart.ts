import { isFrequencyTable } from "./histogram";
import type { ChartKind, ChartViewSpec } from "./types";

export type Row = Record<string, string | number | null>;
export type Combine = "sum" | "mean" | "count" | "none";
export interface CustomSpec {
  kind: ChartKind;
  x: string;
  y: string;
  /** Column that splits the chart into coloured series; "" for none. */
  series: string;
  combine: Combine;
}

const toNumber = (v: unknown): number | null => {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  if (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v))) return Number(v);
  return null;
};

/** Whether each column holds numbers (every filled cell is one) or text/categories. */
export function columnKinds(columns: string[], rows: Row[]): Record<string, "number" | "text"> {
  const out: Record<string, "number" | "text"> = {};
  for (const column of columns) {
    const values = rows.map((r) => r[column]).filter((v) => v !== null && v !== undefined && v !== "");
    out[column] = values.length > 0 && values.every((v) => typeof v === "number") ? "number" : "text";
  }
  return out;
}

/** The chart kinds a combination of columns can be drawn as. */
export function kindsFor(kinds: Record<string, "number" | "text">, spec: Pick<CustomSpec, "x" | "series">): ChartKind[] {
  const out: ChartKind[] = ["BAR", "HORIZONTAL_BAR", "LINE", "AREA", "PIE", "SCATTER"];
  if (spec.series) out.push("STACKED_BAR", "HEATMAP", "SANKEY");
  else out.push("HISTOGRAM");
  return kinds[spec.x] === "number" || kinds[spec.x] === "text" ? out : [];
}

/** Columns to offer for each role: any column on X, a number on Y, any other column as the group. */
export const defaultCombine = (kind: ChartKind): Combine => (kind === "SCATTER" ? "none" : "sum");

/** The rows a custom chart draws: repeated x (and series) values combined with the chosen function, or the raw rows. */
export function customRows(spec: CustomSpec, rows: Row[]): { rows: Row[]; yKey: string } {
  const raw = spec.combine === "none" || spec.kind === "SCATTER";
  if (raw) {
    return {
      rows: rows.filter((r) => toNumber(r[spec.y]) !== null && (spec.kind !== "SCATTER" || toNumber(r[spec.x]) !== null)),
      yKey: spec.y,
    };
  }
  const yKey = spec.combine === "count" ? "Rows" : spec.y;
  const groups = new Map<string, { x: string | number | null; series: string | number | null; values: number[]; n: number }>();
  for (const row of rows) {
    const key = JSON.stringify([row[spec.x], spec.series ? row[spec.series] : null]);
    const group = groups.get(key) ?? { x: row[spec.x] ?? null, series: spec.series ? (row[spec.series] ?? null) : null, values: [], n: 0 };
    group.n += 1;
    const value = toNumber(row[spec.y]);
    if (value !== null) group.values.push(value);
    groups.set(key, group);
  }
  const out: Row[] = [];
  for (const group of groups.values()) {
    const total = group.values.reduce((a, b) => a + b, 0);
    const value = spec.combine === "count" ? group.n : group.values.length === 0 ? null : spec.combine === "mean" ? total / group.values.length : total;
    if (value === null) continue;
    const row: Row = { [spec.x]: group.x, [yKey]: Math.round(value * 1e6) / 1e6 };
    if (spec.series) row[spec.series] = group.series;
    out.push(row);
  }
  return { rows: out, yKey };
}

export function customView(spec: CustomSpec, rows: Row[], label: (key: string) => string): { view: ChartViewSpec; rows: Row[] } | null {
  const { rows: drawn, yKey } = customRows(spec, rows);
  if (drawn.length === 0) return null;
  const verb = spec.combine === "count" ? "Count of rows" : spec.combine === "mean" ? `Average ${label(spec.y)}` : label(spec.y);
  const title = spec.kind === "SCATTER" ? `${label(spec.y)} against ${label(spec.x)}` : `${verb} by ${label(spec.x)}${spec.series ? ` and ${label(spec.series)}` : ""}`;
  return {
    rows: drawn,
    view: {
      chartKind: spec.kind,
      compatibleCharts: [spec.kind],
      chartXKey: spec.x,
      chartYKey: yKey,
      chartSeriesKey: spec.series || undefined,
      chartXLabel: label(spec.x),
      chartYLabel: spec.combine === "count" ? "Rows" : label(spec.y),
      chartTitle: title,
    },
  };
}

const ORDERED_NAME = /day|date|time|week|month|year|hour|age|band|range|decile|quartile|bin/i;
const RATE_NAME = /rate|percent|pct|share|ratio|average|avg|mean|median|per_|proportion|score|probability/i;
const MAX_COMBOS = 900;
const MIN_SCATTER_POINTS = 3;

const distinctCount = (rows: Row[], key: string) => new Set(rows.map((r) => String(r[key]))).size;

/**
 * Every chart the answer table can be drawn as: each kind with each choice of what goes across (a category, or a number
 * with few values), what is measured (each number column, or just the number of rows) and what splits it into groups.
 * Only what cannot be drawn is left out: a single category, a scatter of fewer than three points, a heatmap with too many
 * values, a pie of values that are all zero. Ordered with the simplest first.
 */
export function allCombos(columns: string[], kinds: Record<string, "number" | "text">, rows: Row[]): CustomSpec[] {
  const numeric = columns.filter((c) => kinds[c] === "number");
  const distinct = Object.fromEntries(columns.map((c) => [c, distinctCount(rows, c)]));
  // Across: any category, or a number that takes few values (an age band, a day, a count of 0 to 5).
  const across = columns.filter((c) => distinct[c]! >= 2 && distinct[c]! <= (kinds[c] === "text" ? 60 : 30));
  const splits = columns.filter((c) => distinct[c]! >= 2 && distinct[c]! <= 12);
  const positive = (y: string) => rows.some((r) => typeof r[y] === "number" && (r[y] as number) > 0);
  const out: CustomSpec[] = [];
  const add = (kind: ChartKind, x: string, y: string, series = "", combine?: Combine) => {
    if (out.length >= MAX_COMBOS) return;
    out.push({ kind, x, y, series, combine: combine ?? (kind === "SCATTER" ? "none" : RATE_NAME.test(y) ? "mean" : "sum") });
  };
  const seriesFor = (x: string, y: string) => splits.filter((c) => c !== x && c !== y);
  const placeholder = numeric[0] ?? columns[0] ?? "";

  // Counting rows is only worth drawing when some group has more than one row; otherwise every bar is 1.
  const repeats = (x: string, series = "") => {
    const seen = new Set<string>();
    return rows.some((r) => {
      const key = JSON.stringify([r[x], series ? r[series] : null]);
      if (seen.has(key)) return true;
      seen.add(key);
      return false;
    });
  };

  // Several rows share an x value: only then does splitting by a series make grouped or stacked bars; otherwise each bar is one piece.
  const sharedX = (x: string) => new Set(rows.map((r) => String(r[x]))).size < rows.length;

  for (const x of across) {
    for (const y of numeric) {
      if (y === x) continue;
      add("BAR", x, y);
      add("HORIZONTAL_BAR", x, y);
      add("LINE", x, y);
      add("AREA", x, y);
      // five or more number-like bins with counts make a distribution
      if (positive(y) && isFrequencyTable(rows, x, y)) add("HISTOGRAM", x, y);
      if (positive(y)) add("PIE", x, y);
      for (const series of seriesFor(x, y)) {
        if (sharedX(x)) {
          add("BAR", x, y, series);
          add("HORIZONTAL_BAR", x, y, series);
          add("STACKED_BAR", x, y, series);
          add("LINE", x, y, series);
        }
        if (distinct[x]! <= 24 && distinct[series]! <= 12) add("HEATMAP", x, y, series);
        // a flow from one category to another needs a positive measure and a manageable number of nodes
        if (positive(y) && distinct[x]! + distinct[series]! <= 40) add("SANKEY", x, y, series);
      }
    }
    // The number of rows in each group needs no measure.
    if (repeats(x)) {
      add("BAR", x, placeholder, "", "count");
      add("HORIZONTAL_BAR", x, placeholder, "", "count");
      add("PIE", x, placeholder, "", "count");
    }
    for (const series of seriesFor(x, "")) {
      if (!repeats(x, series)) continue;
      if (sharedX(x)) {
        add("BAR", x, placeholder, series, "count");
        add("STACKED_BAR", x, placeholder, series, "count");
      }
      if (distinct[x]! <= 24 && distinct[series]! <= 12) add("HEATMAP", x, placeholder, series, "count");
      if (distinct[x]! + distinct[series]! <= 40) add("SANKEY", x, placeholder, series, "count");
    }
  }
  if (rows.length >= MIN_SCATTER_POINTS) {
    for (const x of numeric) {
      for (const y of numeric) {
        if (x === y) continue;
        add("SCATTER", x, y);
        for (const series of splits.filter((c) => c !== x && c !== y)) add("SCATTER", x, y, series);
      }
    }
  }
  return out;
}

export function comboLabel(spec: CustomSpec, label: (key: string) => string): string {
  const by = `${label(spec.x)}${spec.series ? ` and ${label(spec.series)}` : ""}`;
  if (spec.combine === "count") return `Number of rows by ${by}`;
  if (spec.kind === "SCATTER") return `${label(spec.y)} against ${label(spec.x)}${spec.series ? `, by ${label(spec.series)}` : ""}`;
  const how = spec.combine === "mean" ? "Average " : spec.combine === "sum" ? "" : "";
  return `${how}${label(spec.y)} by ${by}`;
}

export interface ChartChoices {
  /** Columns that can be drawn as the measure (the height of the bars, the slices, the vertical axis of a scatter). */
  measures: string[];
  /** Columns that can go across: categories, or for a scatter the other measure. */
  across: string[];
}

/** The columns a chart can switch to without leaving it: other measures, and other categories to go across. */
export function chartChoices(rows: Row[], panel: ChartViewSpec): ChartChoices {
  const keys = Object.keys(rows[0] ?? {});
  const kinds = columnKinds(keys, rows);
  const numeric = keys.filter((k) => kinds[k] === "number");
  if (panel.chartKind === "SCATTER") return { measures: numeric, across: numeric };
  if (panel.chartKind === "KAPLAN_MEIER" || panel.chartKind === "FOREST") return { measures: [], across: [] };
  const across = keys.filter(
    (k) => kinds[k] === "text" && k !== panel.chartSeriesKey && distinctCount(rows, k) >= 2 && distinctCount(rows, k) <= 30,
  );
  return { measures: numeric.filter((k) => k !== panel.chartXKey && k !== panel.chartSeriesKey), across };
}

/** The chart with another measure and/or another category across: its title is rewritten and the description (which named the old measure) is dropped. */
export function swapColumns(panel: ChartViewSpec, swap: { x?: string; y?: string } | undefined, label: (key: string) => string): ChartViewSpec {
  if (!swap || (swap.x === undefined && swap.y === undefined)) return panel;
  const x = swap.x ?? panel.chartXKey;
  const y = swap.y ?? panel.chartYKey;
  return {
    ...panel,
    chartXKey: x,
    chartYKey: y,
    chartXLabel: undefined,
    chartYLabel: undefined,
    chartDescription: undefined,
    chartTitle: panel.chartKind === "SCATTER" ? `${label(y)} against ${label(x)}` : `${label(y)} by ${label(x)}${panel.chartSeriesKey ? ` and ${label(panel.chartSeriesKey)}` : ""}`,
  };
}
