import type { AnalysisResult } from "./types";

/** Calm, colour-blind-friendly categorical palette (first colour is the hero; matches the Forge Mini UI). */
export const CHART_COLORS = [
  "#2a78d6",
  "#eb6834",
  "#1baf7a",
  "#eda100",
  "#e87ba4",
  "#6250d6",
  "#9b9a94",
  "#4e2a84",
];

export const CHART_INK = "#1c1a22";
export const CHART_MUTED = "#6b6875";
export const CHART_GRID = "#eeebf3";
export const CHART_FONT =
  'Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif';

export function toNumber(value: string | number | null | undefined): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string" || !value.trim()) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** Compact, human-friendly number: 1,234 / 12.3k / 4.56. */
export function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const abs = Math.abs(value);
  if (abs >= 1_000_000) return `${+(value / 1_000_000).toFixed(2)}M`;
  if (abs >= 10_000) return `${+(value / 1_000).toFixed(1)}k`;
  if (Number.isInteger(value)) return value.toLocaleString("en-US");
  return abs >= 100 ? value.toFixed(0) : abs >= 10 ? value.toFixed(1) : value.toFixed(2);
}

/** "average_bmi" -> "Average bmi". Leaves already-readable labels alone. */
export function prettyLabel(raw: string | undefined): string {
  if (!raw) return "";
  if (/\s/.test(raw)) return raw;
  const spaced = raw.replace(/[_-]+/g, " ").trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

/**
 * The agent sometimes names a measure column as the series key (e.g. a count
 * next to an average). When every x value occurs once, a series adds no grouping
 * and only produces one-bar-per-legend-entry noise, so we ignore it.
 */
export function resolveSeriesKey(result: AnalysisResult): string | undefined {
  const { chartData, chartXKey, chartSeriesKey } = result;
  if (!chartSeriesKey) return undefined;
  const xs = chartData.map((row) => row[chartXKey]);
  const everyXOnce = new Set(xs).size === xs.length;
  return everyXOnce ? undefined : chartSeriesKey;
}
