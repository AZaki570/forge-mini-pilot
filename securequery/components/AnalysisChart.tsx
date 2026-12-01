"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";
import { Download } from "lucide-react";
import { buildEChartsOption } from "@/lib/echartsOptions";
import { CHART_LABELS } from "@/lib/chartLabels";
import type { AnalysisResult, ChartEngine, ChartKind } from "@/lib/types";

type EChartsInstance = { getDataURL: (opts: Record<string, unknown>) => string };

function downloadDataUrl(filename: string, url: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
}

function exportName(result: AnalysisResult, kind: ChartKind, engine: ChartEngine) {
  const base = (result.chartTitle || CHART_LABELS[kind]).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  return `${base || "chart"}-${CHART_LABELS[kind].toLowerCase().replace(/[^a-z0-9]+/g, "-")}-${engine}.png`;
}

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
  exportHandle,
}: {
  result: AnalysisResult;
  chartKind: ChartKind;
  engine: ChartEngine;
  /** When given, the page offers the PNG export itself (a button in its toolbar) and the one on the chart is not drawn. */
  exportHandle?: { current: (() => Promise<boolean>) | null };
}) {
  const echarts = useRef<EChartsInstance | null>(null);
  const plot = useRef<(() => Promise<string>) | null>(null);
  const [exporting, setExporting] = useState(false);
  const [failed, setFailed] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    setWidth(el.clientWidth);
    const watcher = new ResizeObserver(() => setWidth(el.clientWidth));
    watcher.observe(el);
    return () => watcher.disconnect();
  }, []);

  if (result.chartData.length === 0) return null;

  const exportPng = async (): Promise<boolean> => {
    setExporting(true);
    setFailed(false);
    try {
      let url: string | null = null;
      if (engine === "plotly" && plot.current) {
        url = await plot.current();
      } else if (engine === "echarts" && echarts.current) {
        url = echarts.current.getDataURL({ type: "png", pixelRatio: 2, backgroundColor: "#ffffff" });
      }
      if (url) {
        downloadDataUrl(exportName(result, chartKind, engine), url);
        return true;
      }
      setFailed(true);
      return false;
    } catch {
      setFailed(true);
      return false;
    } finally {
      setExporting(false);
    }
  };
  if (exportHandle) exportHandle.current = exportPng;

  return (
    <div ref={box} className="group relative h-full w-full">
      <div
        className="h-full w-full"
        role="img"
        aria-label={result.chartDescription ?? result.chartTitle ?? "Analysis chart"}
      >
        {engine === "plotly" ? (
          <PlotlyAnalysisChart
            result={result}
            chartKind={chartKind}
            onExporter={(fn: () => Promise<string>) => {
              plot.current = fn;
            }}
          />
        ) : (
          <ReactECharts
            option={buildEChartsOption(result, chartKind, { titleWidth: width > 0 ? Math.max(120, width - 96) : undefined })}
            notMerge
            opts={{ renderer: "canvas" }}
            style={{ width: "100%", height: "100%" }}
            onChartReady={(instance: EChartsInstance) => {
              echarts.current = instance;
            }}
          />
        )}
      </div>
      {!exportHandle && (
      <button
        type="button"
        onClick={exportPng}
        disabled={exporting}
        title={failed ? "Export failed. Try again." : `Export ${engine === "plotly" ? "Plotly" : "ECharts"} chart as PNG`}
        className="absolute right-1 top-1 inline-flex items-center gap-1 rounded-md border border-[#e6e4eb] bg-white/90 px-2 py-1 text-[12px] font-semibold text-[#3d3a45] hover:border-[#4e2a84] disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
      >
        <Download className="h-3 w-3" aria-hidden />
        {failed ? "Failed" : exporting ? "Exporting…" : "PNG"}
      </button>
      )}
    </div>
  );
}

export function KpiStrip({ kpis }: { kpis: AnalysisResult["kpis"] }) {
  const shown = kpis.filter(
    (cell) => cell.value !== "\u2014" && cell.value !== "-" && cell.value !== "",
  );
  if (shown.length === 0) return null;
  return (
    <dl className="flex flex-wrap gap-x-5 gap-y-1.5 border-t border-[#eeebf3] pt-3 text-[13px]">
      {shown.map((cell) => (
        <div key={cell.label} className="flex items-baseline gap-1.5">
          <dt className="text-[#6b6875]">{cell.label}</dt>
          <dd className="font-medium tabular-nums text-[#1c1a22]">
            {cell.value}
            {cell.sub && cell.sub !== "\u2014" && (
              <span className="ml-1 font-normal text-[#6b6875]">{cell.sub}</span>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}
