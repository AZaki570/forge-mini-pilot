import type { EChartsOption } from "echarts";
import type { AnalysisResult, ChartKind } from "./types";

const COLORS = ["#111827", "#4b5563", "#6b7280", "#9ca3af", "#d1d5db"];

function numberValue(value: string | number | null | undefined): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string" || !value.trim()) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** Convert agent chart metadata and rows into the ECharts option the UI renders. */
export function buildEChartsOption(
  result: AnalysisResult,
  chartKind: ChartKind,
): EChartsOption {
  const { chartData, chartXKey, chartYKey, chartSeriesKey } = result;
  // Pie charts have one measure. If a grouping series exists, use grouped bars
  // so that dimension remains visible rather than silently discarding it.
  const effectiveChart = chartKind === "PIE" && chartSeriesKey ? "BAR" : chartKind;
  const xValues = [...new Set(chartData.map((row) => row[chartXKey]))];
  const groups = chartSeriesKey
    ? [...new Set(chartData.map((row) => String(row[chartSeriesKey] ?? "Unspecified")))]
    : [""];
  const isPie = effectiveChart === "PIE";

  if (isPie) {
    return {
      animation: false,
      aria: { enabled: true },
      color: COLORS,
      title: result.chartTitle
        ? { text: result.chartTitle, left: "center", textStyle: { fontSize: 13, fontWeight: 500 } }
        : undefined,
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
  const isScatter = effectiveChart === "SCATTER";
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
      type: effectiveChart === "LINE" ? "line" as const : "bar" as const,
      smooth: false,
      showSymbol: effectiveChart === "LINE",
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
