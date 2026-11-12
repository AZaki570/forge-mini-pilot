import type {
  CustomSeriesRenderItemAPI,
  CustomSeriesRenderItemParams,
  CustomSeriesRenderItemReturn,
  EChartsOption,
} from "echarts";
import {
  CHART_COLORS,
  CHART_FONT,
  CHART_GRID,
  CHART_INK,
  CHART_MUTED,
  formatNumber,
  prettyLabel,
  resolveSeriesKey,
  toNumber,
} from "./chartTheme";
import type { AnalysisResult, ChartKind } from "./types";

const AXIS_LINE = { lineStyle: { color: "#d1d5db" } };
const TOOLTIP = {
  backgroundColor: "#ffffff",
  borderColor: "#e6e4eb",
  borderWidth: 1,
  padding: [8, 12],
  textStyle: { color: CHART_INK, fontSize: 12, fontFamily: CHART_FONT },
  extraCssText: "box-shadow:0 8px 24px rgba(17,24,39,.12);border-radius:8px;",
};

function baseTitle(result: AnalysisResult) {
  return result.chartTitle
    ? {
        text: result.chartTitle,
        left: 0,
        top: 0,
        textStyle: {
          fontSize: 15,
          fontWeight: 600,
          color: CHART_INK,
          fontFamily: CHART_FONT,
        },
      }
    : undefined;
}

const valueFmt = (v: unknown) =>
  typeof v === "number" ? formatNumber(v) : String(v ?? "—");

function commonOptions(result: AnalysisResult) {
  return {
    animation: true,
    animationDuration: 600,
    animationEasing: "cubicOut" as const,
    aria: { enabled: true },
    color: CHART_COLORS,
    textStyle: { fontFamily: CHART_FONT, color: CHART_MUTED },
    title: baseTitle(result),
  };
}

function buildKaplanMeierOption(result: AnalysisResult): EChartsOption {
  const { chartData, chartXKey, chartYKey, chartSeriesKey } = result;
  const groups = chartSeriesKey
    ? [...new Set(chartData.map((row) => String(row[chartSeriesKey] ?? "Unspecified")))]
    : [""];
  const hasBounds = Boolean(result.chartLowerKey && result.chartUpperKey);
  const series: NonNullable<EChartsOption["series"]> = [];

  groups.forEach((group, index) => {
    const rows = chartData
      .filter((row) => !chartSeriesKey || String(row[chartSeriesKey] ?? "Unspecified") === group)
      .map((row) => ({
        time: toNumber(row[chartXKey]),
        survival: toNumber(row[chartYKey]),
        lower: result.chartLowerKey ? toNumber(row[result.chartLowerKey]) : null,
        upper: result.chartUpperKey ? toNumber(row[result.chartUpperKey]) : null,
      }))
      .filter(
        (row): row is { time: number; survival: number; lower: number | null; upper: number | null } =>
          row.time !== null && row.survival !== null,
      )
      .sort((a, b) => a.time - b.time);
    const name = group || prettyLabel(result.chartYLabel ?? chartYKey);
    const color = CHART_COLORS[index % CHART_COLORS.length]!;
    const stack = `km-confidence-${index}`;

    if (hasBounds) {
      series.push(
        {
          name,
          type: "line",
          step: "end",
          stack,
          showSymbol: false,
          data: rows.map((row) => [row.time, row.lower ?? row.survival]),
          lineStyle: { opacity: 0 },
          areaStyle: { opacity: 0 },
          tooltip: { show: false },
        },
        {
          name,
          type: "line",
          step: "end",
          stack,
          showSymbol: false,
          data: rows.map((row) => [row.time, (row.upper ?? row.survival) - (row.lower ?? row.survival)]),
          lineStyle: { opacity: 0 },
          areaStyle: { color, opacity: 0.14 },
          tooltip: { show: false },
        },
      );
    }

    series.push({
      name,
      type: "line",
      step: "end",
      showSymbol: false,
      data: rows.map((row) => [row.time, row.survival]),
      lineStyle: { width: 3, color },
      emphasis: { focus: "series" },
    });
  });

  return {
    ...commonOptions(result),
    tooltip: { ...TOOLTIP, trigger: "axis", valueFormatter: valueFmt },
    legend:
      groups.length > 1
        ? { data: groups, bottom: 0, type: "scroll", icon: "circle", itemWidth: 8, itemHeight: 8 }
        : undefined,
    grid: { top: result.chartTitle ? 56 : 28, right: 24, bottom: groups.length > 1 ? 56 : 40, left: 16, containLabel: true },
    xAxis: {
      type: "value",
      name: prettyLabel(result.chartXLabel ?? chartXKey),
      nameLocation: "middle",
      nameGap: 32,
      axisLine: AXIS_LINE,
      axisTick: { show: false },
      splitLine: { show: false },
    },
    yAxis: {
      type: "value",
      min: 0,
      max: 1,
      name: prettyLabel(result.chartYLabel ?? chartYKey),
      axisLabel: { formatter: (value: number) => `${Math.round(value * 100)}%` },
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: CHART_GRID } },
    },
    series,
  };
}

function buildForestOption(result: AnalysisResult): EChartsOption {
  const { chartData, chartXKey, chartYKey, chartSeriesKey } = result;
  const lowerKey = result.chartLowerKey;
  const upperKey = result.chartUpperKey;
  if (!lowerKey || !upperKey) return {};

  const rows = chartData.flatMap((row) => {
    const estimate = toNumber(row[chartXKey]);
    const lower = toNumber(row[lowerKey]);
    const upper = toNumber(row[upperKey]);
    const labelValue = row[chartYKey];
    if (estimate === null || lower === null || upper === null || labelValue === null || labelValue === undefined) {
      return [];
    }
    const group = chartSeriesKey ? String(row[chartSeriesKey] ?? "Unspecified") : "";
    return [{ estimate, lower, upper, label: String(labelValue), group }];
  });
  const groups = chartSeriesKey
    ? [...new Set(rows.map((row) => row.group))]
    : [""];
  const labels = rows.map((row) => row.group ? `${row.label} · ${row.group}` : row.label);
  const series = groups.map((group, index) => {
    const color = CHART_COLORS[index % CHART_COLORS.length]!;
    const groupRows = rows.filter((row) => row.group === group);
    return {
      name: group || prettyLabel(result.chartXLabel ?? chartXKey),
      type: "custom" as const,
      encode: { x: [0, 2, 3], y: 1, tooltip: [0, 2, 3] },
      data: groupRows.map((row) => [
        row.estimate,
        row.group ? `${row.label} · ${row.group}` : row.label,
        row.lower,
        row.upper,
      ]),
      renderItem: (
        _params: CustomSeriesRenderItemParams,
        api: CustomSeriesRenderItemAPI,
      ): CustomSeriesRenderItemReturn => {
        const estimate = Number(api.value(0));
        const label = String(api.value(1));
        const lower = Number(api.value(2));
        const upper = Number(api.value(3));
        const center = api.coord([estimate, label]);
        const left = api.coord([lower, label]);
        const right = api.coord([upper, label]);
        const y = center[1]!;
        const cap = 6;
        return {
          type: "group",
          children: [
            { type: "line", shape: { x1: left[0]!, y1: y, x2: right[0]!, y2: y }, style: { stroke: color, lineWidth: 2 } },
            { type: "line", shape: { x1: left[0]!, y1: y - cap, x2: left[0]!, y2: y + cap }, style: { stroke: color, lineWidth: 2 } },
            { type: "line", shape: { x1: right[0]!, y1: y - cap, x2: right[0]!, y2: y + cap }, style: { stroke: color, lineWidth: 2 } },
            { type: "circle", shape: { cx: center[0]!, cy: y, r: 5 }, style: { fill: color, stroke: "#fff", lineWidth: 1.5 } },
          ],
        };
      },
      markLine:
        index === 0 && result.chartReferenceValue !== undefined
          ? {
              symbol: "none",
              silent: true,
              lineStyle: { color: CHART_MUTED, type: "dashed" as const },
              data: [{ xAxis: result.chartReferenceValue }],
            }
          : undefined,
    };
  });

  return {
    ...commonOptions(result),
    tooltip: { ...TOOLTIP, trigger: "item" },
    legend:
      groups.length > 1
        ? { data: groups, bottom: 0, type: "scroll", icon: "circle", itemWidth: 8, itemHeight: 8 }
        : undefined,
    grid: { top: result.chartTitle ? 56 : 28, right: 32, bottom: groups.length > 1 ? 56 : 32, left: 16, containLabel: true },
    xAxis: {
      type: result.chartLogScale ? "log" : "value",
      name: prettyLabel(result.chartXLabel ?? chartXKey),
      nameLocation: "middle",
      nameGap: 32,
      axisLine: AXIS_LINE,
      axisTick: { show: false },
      splitLine: { lineStyle: { color: CHART_GRID } },
    },
    yAxis: {
      type: "category",
      data: labels,
      inverse: true,
      axisLabel: { color: CHART_INK, width: 200, overflow: "truncate" },
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { show: false },
    },
    series,
  };
}

/** Convert agent chart metadata and rows into the ECharts option the UI renders. */
export function buildEChartsOption(
  result: AnalysisResult,
  chartKind: ChartKind,
): EChartsOption {
  if (chartKind === "KAPLAN_MEIER") return buildKaplanMeierOption(result);
  if (chartKind === "FOREST") return buildForestOption(result);

  const { chartData, chartXKey, chartYKey } = result;
  const chartSeriesKey = resolveSeriesKey(result);
  // Pie charts have one measure. If a grouping series exists, use grouped bars
  // so that dimension remains visible rather than silently discarding it.
  const effectiveChart =
    (chartKind === "PIE" || chartKind === "DONUT") && chartSeriesKey
      ? "BAR"
      : chartKind === "HEATMAP" && !chartSeriesKey
        ? "BAR"
        : chartKind;
  const xValues = [...new Set(chartData.map((row) => row[chartXKey]))];
  const groups = chartSeriesKey
    ? [...new Set(chartData.map((row) => String(row[chartSeriesKey] ?? "Unspecified")))]
    : [""];
  const isDonut = effectiveChart === "DONUT";
  const isPie = effectiveChart === "PIE" || isDonut;
  const xName = prettyLabel(result.chartXLabel ?? chartXKey);
  const yName = prettyLabel(result.chartYLabel ?? chartYKey);
  const hasTitle = Boolean(result.chartTitle);
  const topPad = hasTitle ? 56 : 28;
  const common = commonOptions(result);

  if (isPie) {
    return {
      ...common,
      tooltip: {
        ...TOOLTIP,
        trigger: "item",
        valueFormatter: valueFmt,
      },
      legend: { bottom: 0, type: "scroll", icon: "circle", itemWidth: 8, itemHeight: 8 },
      series: [
        {
          type: "pie",
          radius: isDonut ? ["48%", "72%"] : "70%",
          center: ["50%", hasTitle ? "50%" : "46%"],
          itemStyle: { borderColor: "#fff", borderWidth: 2, borderRadius: 6 },
          label: {
            formatter: "{b}\n{d}%",
            fontSize: 12,
            color: CHART_INK,
            lineHeight: 16,
          },
          labelLine: { length: 12, length2: 10 },
          data: chartData.map((row) => ({
            name: String(row[chartXKey] ?? ""),
            value: toNumber(row[chartYKey]) ?? 0,
          })),
          emphasis: { scale: true, scaleSize: 6 },
        },
      ],
    };
  }

  if (effectiveChart === "HEATMAP" && chartSeriesKey) {
    const heatData: [number, number, number][] = [];
    groups.forEach((group, yIndex) => {
      const groupRows = chartData.filter(
        (row) => String(row[chartSeriesKey] ?? "Unspecified") === group,
      );
      xValues.forEach((x, xIndex) => {
        const row = groupRows.find((candidate) => candidate[chartXKey] === x);
        const value = toNumber(row?.[chartYKey]);
        // An absent category pair is unknown, not a measured zero; leave it blank.
        if (value !== null) heatData.push([xIndex, yIndex, value]);
      });
    });
    const heatValues = heatData.map((cell) => cell[2]);
    const heatMin = heatValues.length > 0 ? Math.min(...heatValues) : 0;
    const heatMax = heatValues.length > 0 ? Math.max(...heatValues) : 1;
    return {
      ...common,
      tooltip: { ...TOOLTIP, position: "top" },
      grid: { top: topPad, right: 24, bottom: 64, left: 16, containLabel: true },
      xAxis: {
        type: "category",
        data: xValues.map((value) => String(value ?? "")),
        splitArea: { show: true },
        axisLine: AXIS_LINE,
        axisTick: { show: false },
        axisLabel: { fontSize: 12, color: CHART_MUTED },
      },
      yAxis: {
        type: "category",
        data: groups,
        splitArea: { show: true },
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { fontSize: 12, color: CHART_MUTED },
      },
      visualMap: {
        min: heatMin,
        max: heatMax === heatMin ? heatMin + 1 : heatMax,
        calculable: false,
        orient: "horizontal",
        left: "center",
        bottom: 8,
        itemWidth: 12,
        itemHeight: 140,
        textStyle: { color: CHART_MUTED, fontSize: 11 },
        inRange: { color: ["#eaf2fc", "#86b6ef", "#1f4f8f"] },
      },
      series: [
        {
          type: "heatmap",
          data: heatData,
          itemStyle: { borderColor: "#fff", borderWidth: 2, borderRadius: 4 },
          label: {
            show: heatData.length <= 36,
            fontSize: 11,
            formatter: (p: { value?: unknown }) =>
              formatNumber((p.value as number[] | undefined)?.[2]),
          },
        },
      ],
    };
  }

  const numericX = chartData.every((row) => toNumber(row[chartXKey]) !== null);
  const isScatter = effectiveChart === "SCATTER";
  const isHorizontal = effectiveChart === "HORIZONTAL_BAR";
  const isStacked = effectiveChart === "STACKED_BAR";
  const isArea = effectiveChart === "AREA";
  const isLineFamily = effectiveChart === "LINE" || effectiveChart === "AREA";
  const multi = groups.length > 1;
  const showValueLabels = !multi && xValues.length <= 12 && !isScatter;
  const legend = multi
    ? { bottom: 0, type: "scroll" as const, icon: "circle", itemWidth: 8, itemHeight: 8 }
    : undefined;
  const bottomPad = multi ? 64 : 40;

  const valueAxis = {
    type: "value" as const,
    axisLabel: {
      fontSize: 12,
      color: CHART_MUTED,
      formatter: (v: number) => formatNumber(v),
    },
    axisLine: { show: false },
    axisTick: { show: false },
    splitLine: { lineStyle: { color: CHART_GRID } },
  };

  if (isHorizontal && !isScatter) {
    return {
      ...common,
      tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: valueFmt },
      legend,
      grid: { top: topPad, right: 48, bottom: bottomPad - 8, left: 16, containLabel: true },
      xAxis: { ...valueAxis, name: yName, nameLocation: "middle", nameGap: 30, nameTextStyle: { color: CHART_MUTED, fontSize: 12 } },
      yAxis: {
        type: "category",
        data: xValues.map((value) => String(value ?? "")),
        axisLabel: { fontSize: 12, color: CHART_INK, width: 140, overflow: "truncate" },
        axisLine: AXIS_LINE,
        axisTick: { show: false },
        inverse: true,
      },
      series: groups.map((group, index) => {
        const groupRows = chartSeriesKey
          ? chartData.filter((row) => String(row[chartSeriesKey] ?? "Unspecified") === group)
          : chartData;
        return {
          name: group || yName,
          type: "bar" as const,
          stack: isStacked ? "stack" : undefined,
          barMaxWidth: 28,
          data: xValues.map((x) => {
            const row = groupRows.find((candidate) => candidate[chartXKey] === x);
            return toNumber(row?.[chartYKey]);
          }),
          itemStyle: { color: CHART_COLORS[index % CHART_COLORS.length], borderRadius: [0, 6, 6, 0] },
          label: showValueLabels
            ? { show: true, position: "right" as const, fontSize: 12, color: CHART_INK, formatter: (p: { value?: unknown }) => valueFmt(p.value) }
            : undefined,
          emphasis: { focus: "series" as const },
        };
      }),
    };
  }

  const series = groups.map((group, index) => {
    const color = CHART_COLORS[index % CHART_COLORS.length]!;
    const groupRows = chartSeriesKey
      ? chartData.filter((row) => String(row[chartSeriesKey] ?? "Unspecified") === group)
      : chartData;

    if (isScatter) {
      return {
        name: group || yName,
        type: "scatter" as const,
        symbolSize: 10,
        data: groupRows.map((row) => [
          numericX ? toNumber(row[chartXKey]) : String(row[chartXKey] ?? ""),
          toNumber(row[chartYKey]),
        ]),
        itemStyle: { color, opacity: 0.8 },
      };
    }

    const data = xValues.map((x) => {
      const row = groupRows.find((candidate) => candidate[chartXKey] === x);
      return toNumber(row?.[chartYKey]);
    });

    if (isLineFamily) {
      return {
        name: group || yName,
        type: "line" as const,
        smooth: 0.25,
        showSymbol: true,
        symbol: "circle",
        symbolSize: 8,
        data,
        itemStyle: { color, borderColor: "#fff", borderWidth: 2 },
        lineStyle: { width: 3, color },
        areaStyle: isArea ? { color, opacity: 0.16 } : undefined,
        label: showValueLabels
          ? { show: true, position: "top" as const, fontSize: 12, color: CHART_INK, formatter: (p: { value?: unknown }) => valueFmt(p.value) }
          : undefined,
        emphasis: { focus: "series" as const },
      };
    }

    return {
      name: group || yName,
      type: "bar" as const,
      stack: isStacked ? "stack" : undefined,
      barMaxWidth: 56,
      data,
      itemStyle: {
        color,
        borderRadius: isStacked ? 0 : [6, 6, 0, 0],
      },
      label: showValueLabels
        ? { show: true, position: "top" as const, fontSize: 12, color: CHART_INK, formatter: (p: { value?: unknown }) => valueFmt(p.value) }
        : undefined,
      emphasis: { focus: "series" as const },
    };
  });

  return {
    ...common,
    tooltip: { ...TOOLTIP, trigger: isScatter ? "item" : "axis", valueFormatter: valueFmt },
    legend,
    grid: { top: topPad + 8, right: 24, bottom: bottomPad, left: 16, containLabel: true },
    xAxis: {
      type: isScatter && numericX ? "value" : "category",
      name: xName,
      nameLocation: "middle",
      nameGap: 32,
      nameTextStyle: { color: CHART_MUTED, fontSize: 12 },
      data: isScatter && numericX ? undefined : xValues.map((value) => String(value ?? "")),
      axisLabel: {
        fontSize: 12,
        color: CHART_MUTED,
        hideOverlap: true,
        rotate: xValues.length > 8 ? 30 : 0,
      },
      axisLine: AXIS_LINE,
      axisTick: { show: false },
      splitLine: { show: false },
    },
    yAxis: {
      ...valueAxis,
      name: yName,
      nameLocation: "end",
      nameGap: 14,
      nameTextStyle: { color: CHART_MUTED, fontSize: 12, align: "left" },
    },
    series,
  };
}
