import { isFrequencyTable } from "./histogram";
import type { ChartKind } from "./types";

function numVal(value: string | number | null | undefined): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string" || !value.trim()) return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

const ALL_KINDS: ChartKind[] = [
  "BAR",
  "LINE",
  "AREA",
  "PIE",
  "DONUT",
  "SCATTER",
  "STACKED_BAR",
  "HORIZONTAL_BAR",
  "HEATMAP",
  "SANKEY",
  "HISTOGRAM",
  "KAPLAN_MEIER",
  "FOREST",
];

const DATE_LIKE = /^\d{4}-\d{2}(-\d{2})?([T ]|$)|^\d{1,2}\/\d{1,2}\/\d{4}$/;
const TIME_NAME = /(^|_|\b)(date|day|week|month|quarter|year|hour|time|period|admit|admission)s?($|_|\b)/i;
/** Whether a column name reads as a count or total (something that adds up), not a rate or an average. */
export const isAdditiveMeasure = (key: string) => ADDITIVE_NAME.test(key) && !RATE_NAME.test(key);

const ADDITIVE_NAME = /(count|^n$|_n$|^n_|num|number|total|patients|records|rows|sum|events|cases|admissions)/i;
const RATE_NAME = /(avg|average|mean|median|rate|pct|percent|proportion|ratio|score|risk|sd|std|odds|hazard)/i;

/** Best-fit chart kinds for a result, strongest first, chosen from the data's shape. */
export function pickRecommendedCharts(input: {
  /** The agent's suggested kind. Only a tie-breaker: the data's shape decides. */
  primaryKind: ChartKind;
  chartData: Record<string, string | number | null>[];
  chartXKey: string;
  chartYKey: string;
  chartSeriesKey?: string;
}): ChartKind[] {
  const { primaryKind, chartData, chartXKey, chartYKey, chartSeriesKey } = input;
  if (chartData.length === 0) return [];
  if (primaryKind === "KAPLAN_MEIER" || primaryKind === "FOREST") {
    return [primaryKind];
  }

  const xs = chartData.map((row) => row[chartXKey]).filter((v) => v !== null && v !== undefined);
  const xVals = [...new Set(xs.map(String))];
  const nCat = xVals.length;
  const series = chartSeriesKey
    ? new Set(chartData.map((row) => String(row[chartSeriesKey] ?? "")))
    : null;
  const hasSeries = Boolean(series && series.size >= 2);
  const numericX = xs.length > 0 && xs.every((v) => numVal(v) !== null);
  const yVals = chartData.map((row) => numVal(row[chartYKey]));
  const numericY = yVals.length > 0 && yVals.every((v) => v !== null);
  const temporal =
    xs.length > 0 &&
    (xs.every((v) => typeof v === "string" && DATE_LIKE.test(v.trim())) ||
      (TIME_NAME.test(chartXKey) && (numericX || nCat >= 3)));
  const longLabels = xVals.some((v) => v.length > 14);
  const yTotal = numericY ? yVals.reduce<number>((a, v) => a + (v ?? 0), 0) : 0;
  const nonNegative = numericY && yVals.every((v) => (v ?? 0) >= 0);
  const sumsToWhole = nonNegative && (Math.abs(yTotal - 100) < 1 || Math.abs(yTotal - 1) < 0.01);
  const additive = ADDITIVE_NAME.test(chartYKey) && !RATE_NAME.test(chartYKey);
  const rateLike = RATE_NAME.test(chartYKey);
  const partToWhole =
    !hasSeries && !temporal && nCat >= 2 && nCat <= 6 && nonNegative && (sumsToWhole || (additive && nCat <= 5));
  // five or more bins along a number line, each with a count: a distribution, not a ranking
  const frequency = !hasSeries && additive && isFrequencyTable(chartData as never, chartXKey, chartYKey);
  const dense = hasSeries && series ? nCat * series.size >= 12 : false;

  const score = (k: ChartKind): number => {
    switch (k) {
      case "LINE":
        if (temporal) return hasSeries ? 100 : 98;
        if (numericX && numericY && nCat >= 6) return 70;
        return nCat >= 3 ? 45 : 25;
      case "AREA":
        if (temporal) return hasSeries ? 60 : 82;
        return nCat >= 6 ? 35 : 20;
      case "SCATTER":
        if (!numericX) return 0;
        return !temporal && numericY && nCat >= 8 ? 99 : 40;
      case "STACKED_BAR":
        if (!hasSeries) return 15;
        if (temporal) return 72;
        return rateLike ? 70 : additive ? 100 : dense ? 90 : 97;
      case "BAR":
        if (hasSeries) return temporal ? 68 : rateLike ? 100 : 90;
        if (temporal) return 70;
        if (partToWhole) return 78;
        if (nCat > 8 || (longLabels && nCat > 4)) return 72;
        return 96;
      case "HORIZONTAL_BAR":
        if (hasSeries) return 50;
        if (nCat > 8 || (longLabels && nCat > 4)) return 99;
        return nCat > 5 ? 84 : 55;
      case "HEATMAP":
        return hasSeries && nCat >= 2 && !temporal ? (dense ? 97 : 62) : 0;
      case "HISTOGRAM":
        return frequency ? 98 : 0;
      case "SANKEY":
        return hasSeries && additive && !temporal ? 96 : 0;
      case "DONUT":
        return partToWhole ? 99 : !hasSeries && nCat >= 2 && nCat <= 8 ? 40 : 5;
      case "PIE":
        return partToWhole ? 90 : !hasSeries && nCat >= 2 && nCat <= 8 ? 36 : 5;
      default:
        return 0;
    }
  };

  const eligible = (k: ChartKind) => {
    if ((k === "PIE" || k === "DONUT") && (hasSeries || nCat > 8 || nCat < 2)) return false;
    if (k === "SCATTER" && !numericX) return false;
    if ((k === "HEATMAP" || k === "SANKEY") && (!hasSeries || nCat < 2)) return false;
    if (k === "SANKEY" && !additive) return false;
    if (k === "HISTOGRAM" && !frequency) return false;
    if (k === "KAPLAN_MEIER" || k === "FOREST") return false;
    return true;
  };

  const bonus = (k: ChartKind) => (k === primaryKind ? 6 : 0);
  const pool = ALL_KINDS.filter(eligible).sort(
    (a, b) => score(b) + bonus(b) - (score(a) + bonus(a)),
  );
  const out = pool.slice(0, 4);
  // Keep the agent's own suggestion on offer even when the data ranks it lower.
  if (eligible(primaryKind) && !out.includes(primaryKind)) out[3] = primaryKind;
  return out;
}
