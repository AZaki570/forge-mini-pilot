import type { ChartKind } from "./types";

/** Backend chart type for each chart the switcher can show. Donut draws as a pie. */
const TYPE_FOR_KIND: Record<ChartKind, string> = {
  BAR: "bar",
  LINE: "line",
  AREA: "area",
  PIE: "pie",
  DONUT: "pie",
  SCATTER: "scatter",
  STACKED_BAR: "stacked_bar",
  HORIZONTAL_BAR: "horizontal_bar",
  HEATMAP: "heatmap",
  SANKEY: "sankey",
  HISTOGRAM: "histogram",
  KAPLAN_MEIER: "kaplan_meier",
  FOREST: "forest",
};

/** The same chart spec, retargeted at another chart type (axes and series stay as they are). */
export function specForKind(spec: Record<string, unknown>, kind: ChartKind): Record<string, unknown> {
  return { ...spec, type: TYPE_FOR_KIND[kind] };
}

/** The chart kind a script for `type` draws, for labelling. */
export function kindForType(type: string): ChartKind | null {
  const hit = (Object.entries(TYPE_FOR_KIND) as [ChartKind, string][]).find(([k, t]) => t === type && k !== "DONUT");
  return hit ? hit[0] : null;
}
