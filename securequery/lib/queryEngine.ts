import type { AnalysisResult, ChartKind } from "./types";

export const SUGGESTED_PROMPTS = [
  "Compare ICU length of stay by admission source.",
  "Is admission SOFA score linked to in-hospital death?",
  "Show the distribution of age by primary diagnosis.",
  "Which variables are most associated with mechanical ventilation?",
] as const;

/** Keep a selected chart when supported; otherwise fall back to the result's default. */
export function pickChartKind(
  result: Pick<AnalysisResult, "compatibleCharts" | "chartKind">,
  selected: ChartKind,
): ChartKind {
  if (result.compatibleCharts.includes(selected)) return selected;
  return result.chartKind;
}
