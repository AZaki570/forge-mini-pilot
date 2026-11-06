"use client";

import Plot from "react-plotly.js";
import { buildPlotlyFigure } from "@/lib/plotlyFigure";
import type { AnalysisResult, ChartKind } from "@/lib/types";

export default function PlotlyAnalysisChart({
  result,
  chartKind,
}: {
  result: AnalysisResult;
  chartKind: ChartKind;
}) {
  const figure = buildPlotlyFigure(result, chartKind);
  return (
    <Plot
      data={figure.data}
      layout={figure.layout}
      config={{ responsive: true, displaylogo: false }}
      useResizeHandler
      style={{ width: "100%", height: "100%" }}
    />
  );
}
