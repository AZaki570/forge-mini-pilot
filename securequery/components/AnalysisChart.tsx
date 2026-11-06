"use client";

import dynamic from "next/dynamic";
import { buildEChartsOption } from "@/lib/echartsOptions";
import type { AnalysisResult, ChartEngine, ChartKind } from "@/lib/types";

const ReactECharts = dynamic(() => import("echarts-for-react"), {
  ssr: false,
  loading: () => (
    <div className="flex h-full items-center justify-center text-[12px] text-[#6b6875]">
      Loading chart…
    </div>
  ),
});

const PlotlyAnalysisChart = dynamic(() => import("./PlotlyAnalysisChart"), {
  ssr: false,
  loading: () => (
    <div className="flex h-full items-center justify-center text-[12px] text-[#6b6875]">
      Loading Plotly…
    </div>
  ),
});

export function AnalysisChart({
  result,
  chartKind,
  engine,
}: {
  result: AnalysisResult;
  chartKind: ChartKind;
  engine: ChartEngine;
}) {
  if (result.chartData.length === 0) return null;

  return (
    <div
      className="h-full w-full"
      role="img"
      aria-label={result.chartDescription ?? result.chartTitle ?? "Analysis chart"}
    >
      {engine === "plotly" ? (
        <PlotlyAnalysisChart result={result} chartKind={chartKind} />
      ) : (
        <ReactECharts
          option={buildEChartsOption(result, chartKind)}
          notMerge
          opts={{ renderer: "canvas" }}
          style={{ width: "100%", height: "100%" }}
        />
      )}
    </div>
  );
}

export function KpiStrip({ kpis }: { kpis: AnalysisResult["kpis"] }) {
  return (
    <div className="grid grid-cols-2 gap-2">
      {kpis.map((cell) => {
        const missing = cell.value === "\u2014" || cell.value === "-" || cell.value === "";
        return (
          <div key={cell.label} className="flex flex-col gap-0.5 rounded-[10px] bg-[#f7f6fa] px-3 py-2.5">
            <div className="text-[11px] text-[#6b6875]">{cell.label}</div>
            {missing ? (
              <div className="text-[14px] italic text-[#9ca3af]">Not available</div>
            ) : (
              <div className="text-[22px] font-bold leading-tight tabular-nums text-[#1c1a22]">{cell.value}</div>
            )}
            {cell.sub && <div className="text-[11px] text-[#6b6875]">{cell.sub}</div>}
          </div>
        );
      })}
    </div>
  );
}
