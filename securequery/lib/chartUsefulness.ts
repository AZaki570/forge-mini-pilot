import type { ChartViewSpec } from "./types";

type Row = Record<string, string | number | null>;

function numeric(value: string | number | null | undefined): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string" && value.trim() !== "") {
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

function distinct(values: number[]): number {
  return new Set(values.map((v) => Math.round(v * 1e9) / 1e9)).size;
}

/** The share of the plotted values taken by the single most repeated value (1 means they are all the same). */
function repeatedShare(values: number[]): number {
  const counts = new Map<number, number>();
  for (const v of values) {
    const key = Math.round(v * 1e9) / 1e9;
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return values.length === 0 ? 1 : Math.max(...counts.values()) / values.length;
}

/** Fewer values than this is two or three numbers, which the table already shows better. */
const MIN_POINTS = 3;
/** One value repeated in this share of the points (for example 100, 0, 0) leaves almost nothing to compare. */
const MOSTLY_THE_SAME = 2 / 3;

/**
 * Whether a chart tells the reader anything the table does not. A chart with only a couple of values, one that is
 * mostly one repeated value (100, 0, 0), or a pie of one slice or equal slices, only repeats the numbers, so it is
 * left out instead of shown.
 */
export function chartCarriesInformation(rows: Row[], view: ChartViewSpec): boolean {
  if (rows.length === 0) return false;
  const kind = view.chartKind;
  const y = rows.map((r) => numeric(r[view.chartYKey])).filter((v): v is number => v !== null);

  if (kind === "FOREST") return rows.some((r) => numeric(r[view.chartXKey]) !== null);
  if (kind === "KAPLAN_MEIER") return rows.length >= 2 && y.length >= 2;

  if (kind === "SCATTER") {
    const pairs = rows
      .map((r) => [numeric(r[view.chartXKey]), numeric(r[view.chartYKey])] as const)
      .filter((p): p is readonly [number, number] => p[0] !== null && p[1] !== null);
    return pairs.length >= 3 && distinct(pairs.map((p) => p[0])) >= 2 && distinct(pairs.map((p) => p[1])) >= 2;
  }

  // A pie only draws the positive values; a bar, line, area, stack or heatmap draws all of them.
  const plotted = kind === "PIE" || kind === "DONUT" ? y.filter((v) => v > 0) : y;
  if (plotted.length < MIN_POINTS) return false;
  return repeatedShare(plotted) < MOSTLY_THE_SAME;
}

/** Keeps only the charts worth showing. */
export function usefulCharts(rows: Row[], views: ChartViewSpec[]): ChartViewSpec[] {
  return views.filter((view) => chartCarriesInformation(rows, view));
}
