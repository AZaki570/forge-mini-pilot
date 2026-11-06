"use client";

import dynamic from "next/dynamic";
import { buildEChartsOption } from "@/lib/echartsOptions";
import type { AnalysisResult, ChartEngine, ChartKind } from "@/lib/types";

const ReactECharts = dynamic(() => import("echarts-for-react"), {
  ssr: false,
  loading: () => (
    <div className="flex h-full items-center justify-center text-[12px] text-[#6b7280]">
      Loading chart…
    </div>
  ),
});

const PlotlyAnalysisChart = dynamic(() => import("./PlotlyAnalysisChart"), {
  ssr: false,
  loading: () => (
    <div className="flex h-full items-center justify-center text-[12px] text-[#6b7280]">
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
    <div className="grid grid-cols-2 gap-px border border-[#e5e7eb] bg-[#e5e7eb]">
      {kpis.map((cell) => (
        <div key={cell.label} className="bg-white p-2">
          <div className="text-[11px] text-[#6b7280]">{cell.label}</div>
          <div className="font-mono text-[11px] text-[#111827]">{cell.value}</div>
          {cell.sub && (
            <div className="text-[10px] text-[#9ca3af]">{cell.sub}</div>
          )}
        </div>
      ))}
    </div>
  );
}
