import type { ChartKind } from "./types";

export const CHART_LABELS: Record<ChartKind, string> = {
  BAR: "Bar",
  LINE: "Line",
  AREA: "Area",
  PIE: "Pie",
  DONUT: "Donut",
  SCATTER: "Scatter",
  STACKED_BAR: "Stacked bar",
  HORIZONTAL_BAR: "Horizontal",
  HEATMAP: "Heatmap",
  SANKEY: "Sankey",
  HISTOGRAM: "Histogram",
  KAPLAN_MEIER: "Kaplan–Meier",
  FOREST: "Forest plot",
};
