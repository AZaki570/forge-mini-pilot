import type { EChartsOption } from "echarts";
import type {
  CategoricalBreakdown,
  ContinuousSummary,
  CorrelationMatrix,
  CorrelationPair,
  MissingnessRow,
} from "./datasetInsights";
import { shortName } from "./axisLabel";
import {
  CHART_COLORS,
  CHART_FONT,
  CHART_GRID,
  CHART_INK,
  CHART_MUTED,
  formatNumber,
} from "./chartTheme";

const TOOLTIP = {
  backgroundColor: "#ffffff",
  borderColor: "#e6e4eb",
  borderWidth: 1,
  padding: [8, 12],
  textStyle: { color: CHART_INK, fontSize: 12, fontFamily: CHART_FONT },
  extraCssText: "box-shadow:0 8px 24px rgba(17,24,39,.12);border-radius:8px;",
};

const base = {
  animation: true,
  animationDuration: 500,
  animationEasing: "cubicOut" as const,
  aria: { enabled: true },
  color: CHART_COLORS,
  textStyle: { fontFamily: CHART_FONT, color: CHART_MUTED },
};

const valueAxis = {
  type: "value" as const,
  axisLabel: { fontSize: 12, color: CHART_MUTED, formatter: (v: number) => formatNumber(v) },
  axisLine: { show: false },
  axisTick: { show: false },
  splitLine: { lineStyle: { color: CHART_GRID } },
};

const barLabel = (formatter: (v: unknown) => string) => ({
  show: true,
  position: "right" as const,
  fontSize: 12,
  color: CHART_INK,
  formatter: (p: { value?: unknown }) => formatter(p.value),
});

export function missingnessOption(rows: MissingnessRow[]): EChartsOption {
  const top = rows.filter((r) => r.missingPct > 0).slice(0, 10);
  return {
    ...base,
    tooltip: {
      ...TOOLTIP,
      trigger: "axis",
      axisPointer: { type: "shadow" },
      valueFormatter: (v) => `${formatNumber(Number(v))}%`,
    },
    grid: { top: 8, right: 48, bottom: 24, left: 8, containLabel: true },
    xAxis: {
      ...valueAxis,
      max: Math.min(100, Math.ceil(((top[0]?.missingPct ?? 10) * 1.2) / 10) * 10),
      axisLabel: { ...valueAxis.axisLabel, formatter: "{value}%" },
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: top.map((r) => r.variable),
      axisLabel: { fontSize: 12, color: CHART_INK, width: 150, overflow: "truncate" },
      axisLine: { lineStyle: { color: "#cfc9df" } },
      axisTick: { show: false },
    },
    series: [
      {
        name: "Missing",
        type: "bar",
        barMaxWidth: 18,
        data: top.map((r) => ({
          value: Number(r.missingPct.toFixed(2)),
          itemStyle: {
            color: r.missingPct >= 25 ? "#b91c1c" : r.missingPct >= 5 ? "#d97706" : "#86b6ef",
            borderRadius: [0, 4, 4, 0],
          },
        })),
        label: barLabel((v) => `${formatNumber(Number(v))}%`),
      },
    ],
  };
}

export function typeMixOption(typeMix: { type: string; count: number }[]): EChartsOption {
  const total = typeMix.reduce((s, t) => s + t.count, 0);
  return {
    ...base,
    tooltip: { ...TOOLTIP, trigger: "item", formatter: "{b}: {c} ({d}%)" },
    legend: {
      bottom: 0,
      icon: "circle",
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { fontSize: 12, color: CHART_INK },
      formatter: (name: string) => `${name} ${typeMix.find((t) => t.type === name)?.count ?? ""}`,
    },
    title: {
      text: String(total),
      subtext: "variables",
      left: "center",
      top: "36%",
      textStyle: { fontSize: 24, fontWeight: 600, color: CHART_INK },
      subtextStyle: { fontSize: 12, color: CHART_MUTED },
    },
    series: [
      {
        type: "pie",
        radius: ["52%", "74%"],
        center: ["50%", "46%"],
        itemStyle: { borderColor: "#fff", borderWidth: 2, borderRadius: 4 },
        label: { show: false },
        data: typeMix.map((t) => ({ name: t.type, value: t.count })),
      },
    ],
  };
}

export function correlationBarsOption(pairs: CorrelationPair[]): EChartsOption {
  return {
    ...base,
    tooltip: {
      ...TOOLTIP,
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params: unknown) => {
        const p = (params as { dataIndex: number }[])[0]!;
        const pair = pairs[p.dataIndex]!;
        return `${pair.varA} / ${pair.varB}<br/>r = ${formatNumber(pair.r)}`;
      },
    },
    grid: { top: 8, right: 40, bottom: 24, left: 8, containLabel: true },
    xAxis: { ...valueAxis, min: -1, max: 1 },
    yAxis: {
      type: "category",
      inverse: true,
      data: pairs.map((p) => `${p.varA} / ${p.varB}`),
      axisLabel: {
        fontSize: 12,
        color: CHART_INK,
        formatter: (v: string) => {
          const [a = "", b = ""] = v.split(" / ");
          return `${shortName(a, 13)} / ${shortName(b, 13)}`;
        },
      },
      axisLine: { lineStyle: { color: "#cfc9df" } },
      axisTick: { show: false },
    },
    series: [
      {
        name: "Pearson r",
        type: "bar",
        barMaxWidth: 18,
        data: pairs.map((p) => ({
          value: Number(p.r.toFixed(3)),
          itemStyle: {
            color: p.r >= 0 ? "#2a78d6" : "#eb6834",
            borderRadius: p.r >= 0 ? [0, 4, 4, 0] : [4, 0, 0, 4],
          },
        })),
        label: {
          show: true,
          fontSize: 12,
          color: CHART_INK,
          position: "right",
          formatter: (p: { value?: unknown }) => formatNumber(Number(p.value)),
        },
      },
    ],
  };
}

export function correlationHeatmapOption(matrix: CorrelationMatrix): EChartsOption {
  return {
    ...base,
    tooltip: {
      ...TOOLTIP,
      position: "top",
      formatter: (p: unknown) => {
        const v = (p as { value: [number, number, number] }).value;
        return `${matrix.variables[v[1]]} / ${matrix.variables[v[0]]}<br/>r = ${formatNumber(v[2])}`;
      },
    },
    grid: { top: 8, right: 16, bottom: 64, left: 8, containLabel: true },
    xAxis: {
      type: "category",
      data: matrix.variables,
      axisLabel: {
        fontSize: 11,
        color: CHART_MUTED,
        rotate: 45,
        interval: 0,
        formatter: (v: string) => shortName(v, 14),
      },
      axisTick: { show: false },
      axisLine: { show: false },
      splitArea: { show: false },
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: matrix.variables,
      axisLabel: { fontSize: 11, color: CHART_MUTED, interval: 0, formatter: (v: string) => shortName(v, 16) },
      axisTick: { show: false },
      axisLine: { show: false },
    },
    visualMap: {
      min: -1,
      max: 1,
      calculable: false,
      orient: "horizontal",
      left: "center",
      bottom: 0,
      itemWidth: 12,
      itemHeight: 120,
      text: ["+1", "-1"],
      textStyle: { color: CHART_MUTED, fontSize: 11 },
      inRange: { color: ["#eb6834", "#ffffff", "#2a78d6"] },
    },
    series: [
      {
        type: "heatmap",
        data: matrix.cells,
        itemStyle: { borderColor: "#fff", borderWidth: 2, borderRadius: 3 },
        label: {
          show: matrix.variables.length <= 7,
          fontSize: 11,
          formatter: (p: { value?: unknown }) => formatNumber((p.value as number[])[2]),
        },
      },
    ],
  };
}

/** Least-squares line over the sampled points, as two end points. */
function trendLine(points: { x: number; y: number }[]): [number, number][] {
  const n = points.length;
  if (n < 2) return [];
  const mx = points.reduce((s, p) => s + p.x, 0) / n;
  const my = points.reduce((s, p) => s + p.y, 0) / n;
  let num = 0;
  let den = 0;
  for (const p of points) {
    num += (p.x - mx) * (p.y - my);
    den += (p.x - mx) ** 2;
  }
  if (den === 0) return [];
  const slope = num / den;
  const xs = points.map((p) => p.x);
  const x0 = Math.min(...xs);
  const x1 = Math.max(...xs);
  return [
    [x0, my + slope * (x0 - mx)],
    [x1, my + slope * (x1 - mx)],
  ];
}

export function scatterOption(
  points: { x: number; y: number }[],
  xName: string,
  yName: string,
): EChartsOption {
  return {
    ...base,
    tooltip: { ...TOOLTIP, trigger: "item", valueFormatter: (v) => formatNumber(Number(v)) },
    grid: { top: 16, right: 20, bottom: 44, left: 8, containLabel: true },
    xAxis: { ...valueAxis, scale: true, name: shortName(xName, 40), nameLocation: "middle", nameGap: 28, nameTextStyle: { color: CHART_MUTED, fontSize: 12 }, splitLine: { show: false } },
    yAxis: { ...valueAxis, scale: true, name: shortName(yName, 40), nameLocation: "end", nameTextStyle: { color: CHART_MUTED, fontSize: 12, align: "left" } },
    series: [
      {
        type: "scatter",
        symbolSize: 8,
        itemStyle: { color: "#2a78d6", opacity: 0.55 },
        data: points.map((p) => [p.x, p.y]),
      },
      {
        type: "line",
        silent: true,
        symbol: "none",
        lineStyle: { color: "#5091cd", width: 2, type: "dashed" },
        data: trendLine(points),
        tooltip: { show: false },
      },
    ],
  };
}

/** Index of the histogram bin that holds the median observation. */
export function medianBinIndex(bins: { count: number }[]): number {
  const total = bins.reduce((sum, bin) => sum + bin.count, 0);
  let running = 0;
  for (let i = 0; i < bins.length; i++) {
    running += bins[i]!.count;
    if (running >= total / 2) return i;
  }
  return -1;
}

export function histogramOption(summary: Pick<ContinuousSummary, "histogram">): EChartsOption {
  const mid = medianBinIndex(summary.histogram);
  return {
    ...base,
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" } },
    grid: { top: 12, right: 8, bottom: 8, left: 8, containLabel: true },
    xAxis: {
      type: "category",
      data: summary.histogram.map((b) => b.bin),
      axisLabel: { fontSize: 11, color: CHART_MUTED, hideOverlap: true },
      axisTick: { show: false },
      axisLine: { lineStyle: { color: "#cfc9df" } },
    },
    yAxis: { ...valueAxis, minInterval: 1 },
    series: [
      {
        name: "Count",
        type: "bar",
        barCategoryGap: "8%",
        data: summary.histogram.map((b, i) => ({
          value: b.count,
          itemStyle: { color: i === mid ? "#2a78d6" : "#86b6ef", borderRadius: [3, 3, 0, 0] },
        })),
      },
    ],
  };
}

export function prevalenceOption(rows: { variable: string; ratePct: number; n: number }[]): EChartsOption {
  const shown = rows.slice(0, 12);
  return {
    ...base,
    tooltip: {
      ...TOOLTIP,
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params: unknown) => {
        const p = (params as { dataIndex: number }[])[0]!;
        const r = shown[p.dataIndex]!;
        return `${r.variable}<br/>${formatNumber(r.ratePct)}% yes (n ${formatNumber(r.n)})`;
      },
    },
    grid: { top: 4, right: 56, bottom: 4, left: 8, containLabel: true },
    xAxis: { ...valueAxis, show: false, min: 0, max: 100 },
    yAxis: {
      type: "category",
      inverse: true,
      data: shown.map((r) => r.variable),
      axisLabel: { fontSize: 12, color: CHART_INK, formatter: (v: string) => shortName(v, 22) },
      axisLine: { show: false },
      axisTick: { show: false },
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 18,
        data: shown.map((r) => ({ value: r.ratePct, itemStyle: { color: CHART_COLORS[0], borderRadius: [0, 4, 4, 0] } })),
        label: barLabel((v) => `${formatNumber(Number(v))}%`),
      },
    ],
  };
}

export interface RankedBar {
  label: string;
  value: number;
  /** Full text for the hover tooltip. */
  tip?: string;
  color?: string;
}

/** Horizontal bars ranked top to bottom, with long labels shortened from the middle. */
export function rankedBarsOption(
  rows: RankedBar[],
  opts: { min?: number; max?: number; format?: (v: number) => string; labelChars?: number } = {},
): EChartsOption {
  const fmt = opts.format ?? ((v: number) => formatNumber(v));
  const chars = opts.labelChars ?? 24;
  return {
    ...base,
    tooltip: {
      ...TOOLTIP,
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params: unknown) => {
        const p = (params as { dataIndex: number }[])[0]!;
        const r = rows[p.dataIndex]!;
        return r.tip ?? `${r.label}<br/>${fmt(r.value)}`;
      },
    },
    grid: { top: 4, right: 64, bottom: 4, left: 8, containLabel: true },
    xAxis: { ...valueAxis, show: false, min: opts.min, max: opts.max },
    yAxis: {
      type: "category",
      inverse: true,
      data: rows.map((r) => r.label),
      axisLabel: { fontSize: 12, color: CHART_INK, interval: 0, formatter: (v: string) => shortName(v, chars) },
      axisLine: { show: opts.min !== undefined && opts.min < 0, lineStyle: { color: "#cfc9df" } },
      axisTick: { show: false },
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 18,
        data: rows.map((r) => ({
          value: r.value,
          itemStyle: { color: r.color ?? CHART_COLORS[0], borderRadius: r.value >= 0 ? [0, 4, 4, 0] : [4, 0, 0, 4] },
        })),
        label: barLabel((v) => fmt(Number(v))),
      },
    ],
  };
}

export function categoryOption(cat: CategoricalBreakdown): EChartsOption {
  return {
    ...base,
    tooltip: {
      ...TOOLTIP,
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params: unknown) => {
        const p = (params as { dataIndex: number }[])[0]!;
        const c = cat.categories[p.dataIndex]!;
        return `${c.value}<br/>${formatNumber(c.count)} (${formatNumber(c.pct)}%)`;
      },
    },
    grid: { top: 4, right: 72, bottom: 4, left: 8, containLabel: true },
    xAxis: { ...valueAxis, show: false },
    yAxis: {
      type: "category",
      inverse: true,
      data: cat.categories.map((c) => c.value),
      axisLabel: { fontSize: 12, color: CHART_INK, formatter: (v: string) => shortName(v, 20) },
      axisLine: { show: false },
      axisTick: { show: false },
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 20,
        data: cat.categories.map((c, i) => ({
          value: c.count,
          itemStyle: {
            color: c.value === "Other" ? "#b8b5c0" : CHART_COLORS[i % CHART_COLORS.length],
            borderRadius: [0, 4, 4, 0],
          },
        })),
        label: {
          show: true,
          position: "right",
          fontSize: 12,
          color: CHART_INK,
          formatter: (p: { dataIndex: number }) => {
            const c = cat.categories[p.dataIndex]!;
            return `${formatNumber(c.count)} · ${formatNumber(c.pct)}%`;
          },
        },
      },
    ],
  };
}

/** Records per day / week / month for a date column. Quiet periods stay visible as zero. */
export function timelineOption(bins: { label: string; count: number }[]): EChartsOption {
  return {
    ...base,
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" } },
    grid: { top: 12, right: 8, bottom: 8, left: 8, containLabel: true },
    xAxis: {
      type: "category",
      data: bins.map((b) => b.label),
      axisLabel: { fontSize: 11, color: CHART_MUTED, hideOverlap: true },
      axisTick: { show: false },
      axisLine: { lineStyle: { color: "#cfc9df" } },
    },
    yAxis: { ...valueAxis, minInterval: 1 },
    series: [
      {
        name: "Records",
        type: "bar",
        barCategoryGap: bins.length > 60 ? "0%" : "12%",
        itemStyle: { color: "#2a78d6", borderRadius: [2, 2, 0, 0] },
        data: bins.map((b) => b.count),
      },
    ],
  };
}
