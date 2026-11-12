"use client";

import Plot from "react-plotly.js";
import { buildPlotlyFigure } from "@/lib/plotlyFigure";
import type { AnalysisResult, ChartKind } from "@/lib/types";

type ToImage = (el: HTMLElement, opts: Record<string, unknown>) => Promise<string>;

export default function PlotlyAnalysisChart({
  result,
  chartKind,
  onExporter,
}: {
  result: AnalysisResult;
  chartKind: ChartKind;
  /** Hands the caller a function that renders the current plot to a PNG data URL. */
  onExporter?: (exportPng: () => Promise<string>) => void;
}) {
  // plotly.js is browser-only, so the export lives here with the other plotly imports.
  const register = (graphDiv: HTMLElement) =>
    onExporter?.(async () => {
      // Same prebuilt bundle react-plotly.js renders with; the source build needs a node-only shader transform.
      // @ts-expect-error the prebuilt bundle ships no type declarations
      const mod = (await import("plotly.js/dist/plotly")) as unknown as {
        default?: { toImage: ToImage };
        toImage?: ToImage;
      };
      const toImage = (mod.default?.toImage ?? mod.toImage)!;
      return toImage(graphDiv, { format: "png", width: 1200, height: 700, scale: 2 });
    });
  const figure = buildPlotlyFigure(result, chartKind);
  return (
    <Plot
      data={figure.data}
      layout={figure.layout}
      config={{ responsive: true, displaylogo: false, displayModeBar: false }}
      useResizeHandler
      onInitialized={(_figure, graphDiv) => register(graphDiv)}
      onUpdate={(_figure, graphDiv) => register(graphDiv)}
      style={{ width: "100%", height: "100%" }}
    />
  );
}
