"use client";

import dynamic from "next/dynamic";
import type { EChartsOption } from "echarts";
import type { AnalysisResult, ChartKind } from "@/lib/types";

const ReactECharts = dynamic(() => import("echarts-for-react"), {
  ssr: false,
  loading: () => (
    <div className="flex h-full items-center justify-center text-[12px] text-[#6b7280]">
      Loading chart…
    </div>
  ),
});

const COLORS = ["#111827", "#4b5563", "#6b7280", "#9ca3af", "#d1d5db"];

function numberValue(value: string | number | null | undefined): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string" || !value.trim()) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function chartOption(result: AnalysisResult, chartKind: ChartKind): EChartsOption {
  const { chartData, chartXKey, chartYKey, chartSeriesKey } = result;
  const xValues = [...new Set(chartData.map((row) => row[chartXKey]))];
  const groups = chartSeriesKey
    ? [...new Set(chartData.map((row) => String(row[chartSeriesKey] ?? "Unspecified")))]
    : [""];
  const isPie = chartKind === "PIE";

  if (isPie) {
    return {
      animation: false,
      aria: { enabled: true },
      color: COLORS,
      tooltip: { trigger: "item" },
      legend: { bottom: 0, type: "scroll" },
      series: [
        {
          type: "pie",
          radius: ["42%", "70%"],
          data: chartData.map((row) => ({
            name: String(row[chartXKey] ?? ""),
            value: numberValue(row[chartYKey]) ?? 0,
          })),
          emphasis: { scale: true },
        },
      ],
    };
  }

  const numericX = chartData.every((row) => numberValue(row[chartXKey]) !== null);
  const isScatter = chartKind === "SCATTER";
  const series = groups.map((group, index) => {
    const groupRows = chartSeriesKey
      ? chartData.filter((row) => String(row[chartSeriesKey] ?? "Unspecified") === group)
      : chartData;

    if (isScatter) {
      return {
        name: group || result.chartYLabel || chartYKey,
        type: "scatter" as const,
        symbolSize: 7,
        data: groupRows.map((row) => [
          numericX ? numberValue(row[chartXKey]) : String(row[chartXKey] ?? ""),
          numberValue(row[chartYKey]),
        ]),
        itemStyle: { color: COLORS[index % COLORS.length] },
      };
    }

    return {
      name: group || result.chartYLabel || chartYKey,
      type: chartKind === "LINE" ? "line" as const : "bar" as const,
      smooth: false,
      showSymbol: chartKind === "LINE",
      symbolSize: 6,
      data: xValues.map((x) => {
        const row = groupRows.find((candidate) => candidate[chartXKey] === x);
        return numberValue(row?.[chartYKey]);
      }),
      itemStyle: { color: COLORS[index % COLORS.length] },
      lineStyle: { width: 2 },
    };
  });

  return {
    animation: false,
    aria: { enabled: true },
    color: COLORS,
    title: result.chartTitle
      ? { text: result.chartTitle, left: "center", textStyle: { fontSize: 13, fontWeight: 500 } }
      : undefined,
    tooltip: { trigger: "axis" },
    legend: groups.length > 1 ? { bottom: 0, type: "scroll" } : undefined,
    grid: { top: result.chartTitle ? 42 : 20, right: 18, bottom: groups.length > 1 ? 48 : 36, left: 58 },
    xAxis: {
      type: isScatter && numericX ? "value" : "category",
      name: result.chartXLabel ?? chartXKey,
      nameLocation: "middle",
      nameGap: 28,
      data: isScatter && numericX ? undefined : xValues.map((value) => String(value ?? "")),
      axisLabel: { fontSize: 10, rotate: xValues.length > 8 ? 30 : 0 },
      splitLine: { show: false },
    },
    yAxis: {
      type: "value",
      name: result.chartYLabel ?? chartYKey,
      nameLocation: "middle",
      nameGap: 42,
      axisLabel: { fontSize: 10 },
      splitLine: { lineStyle: { color: "#e5e7eb", type: "dashed" } },
    },
    series,
  };
}

export function AnalysisChart({
  result,
  chartKind,
}: {
  result: AnalysisResult;
  chartKind: ChartKind;
}) {
  if (result.chartData.length === 0) return null;

  return (
    <div
      className="h-full w-full"
      role="img"
      aria-label={result.chartDescription ?? result.chartTitle ?? "Analysis chart"}
    >
      <ReactECharts
        option={chartOption(result, chartKind)}
        notMerge
        opts={{ renderer: "canvas" }}
        style={{ width: "100%", height: "100%" }}
      />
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
