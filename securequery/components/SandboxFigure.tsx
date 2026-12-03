"use client";

import Plot from "react-plotly.js";
import type { Data, Layout } from "plotly.js";
import type { SandboxFigureData } from "@/lib/pythonSandbox";

/**
 * A Plotly figure from the Python sandbox, drawn in the browser. The server only checks it and sends it as data (no
 * remote URLs, no map tiles), so it needs no browser engine of its own. The camera button in the toolbar saves a PNG.
 */
export default function SandboxFigure({ figure }: { figure: SandboxFigureData }) {
  return (
    <Plot
      data={figure.data as unknown as Data[]}
      layout={{ autosize: true, ...(figure.layout as Partial<Layout>) }}
      config={{ responsive: true, displaylogo: false, toImageButtonOptions: { format: "png", scale: 2 } }}
      useResizeHandler
      style={{ width: "100%", height: "420px" }}
    />
  );
}
