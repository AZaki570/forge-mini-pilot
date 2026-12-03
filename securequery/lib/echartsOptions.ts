import { isFrequencyTable, markColor, quartileMarks, shareText, sortedBins } from "./histogram";
import { isAdditiveMeasure } from "./chartRecommendations";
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

export interface ChartLayoutHints {
  /** Pixels the title may use before it is cut with an ellipsis (the chart's width minus the PNG button). */
  titleWidth?: number;
}

function baseTitle(result: AnalysisResult, hints: ChartLayoutHints = {}) {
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
          ...(hints.titleWidth ? { width: hints.titleWidth, overflow: "truncate" as const } : {}),
        },
      }
    : undefined;
}

const valueFmt = (v: unknown) =>
  typeof v === "number" ? formatNumber(v) : String(v ?? "—");

function commonOptions(result: AnalysisResult, hints: ChartLayoutHints = {}) {
  return {
    animation: true,
    animationDuration: 600,
    animationEasing: "cubicOut" as const,
    aria: { enabled: true },
    color: CHART_COLORS,
    textStyle: { fontFamily: CHART_FONT, color: CHART_MUTED },
    title: baseTitle(result, hints),
  };
}

function buildKaplanMeierOption(result: AnalysisResult, hints: ChartLayoutHints = {}): EChartsOption {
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
    ...commonOptions(result, hints),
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

function buildForestOption(result: AnalysisResult, hints: ChartLayoutHints = {}): EChartsOption {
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
    ...commonOptions(result, hints),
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
  hints: ChartLayoutHints = {},
): EChartsOption {
  if (chartKind === "KAPLAN_MEIER") return buildKaplanMeierOption(result, hints);
  if (chartKind === "FOREST") return buildForestOption(result, hints);

  const { chartXKey, chartYKey } = result;
  // A histogram is a frequency table drawn as touching bars along the number line, with Q1, median and Q3 marked.
  const histogram =
    chartKind === "HISTOGRAM" && !result.chartSeriesKey && isFrequencyTable(result.chartData, chartXKey, chartYKey);
  const chartData = histogram ? sortedBins(result.chartData, chartXKey) : result.chartData;
  const marks = histogram ? quartileMarks(chartData, chartXKey, chartYKey) : [];
  // A heatmap needs its series even when every x value occurs once (it is then a sparse grid, not a bar).
  const chartSeriesKey = chartKind === "HEATMAP" || chartKind === "SANKEY" ? result.chartSeriesKey : resolveSeriesKey(result);
  // Pie charts have one measure. If a grouping series exists, use grouped bars
  // so that dimension remains visible rather than silently discarding it.
  const effectiveChart =
    (chartKind === "PIE" || chartKind === "DONUT") && chartSeriesKey
      ? "BAR"
      : (chartKind === "HEATMAP" || chartKind === "SANKEY") && !chartSeriesKey
        ? "BAR"
        : chartKind === "HISTOGRAM"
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
  const common = commonOptions(result, hints);

  if (isPie) {
    const manySlices = chartData.length > 8;
    return {
      ...common,
      tooltip: {
        ...TOOLTIP,
        trigger: "item",
        valueFormatter: valueFmt,
      },
      // Few slices: each is named on the chart, so a legend would only repeat it. Many slices: a legend, no labels.
      legend: manySlices ? { bottom: 0, type: "scroll", icon: "circle", itemWidth: 8, itemHeight: 8 } : undefined,
      series: [
        {
          type: "pie",
          radius: isDonut ? ["30%", "46%"] : "46%",
          center: ["50%", hasTitle ? "56%" : "50%"],
          avoidLabelOverlap: true,
          itemStyle: { borderColor: "#fff", borderWidth: 2, borderRadius: 6 },
          label: {
            show: !manySlices,
            formatter: "{b}\n{d}%",
            fontSize: 12,
            color: CHART_INK,
            lineHeight: 16,
            // anchored to the chart's left and right edges, so a long name is cut with an ellipsis, never off the canvas
            alignTo: "edge" as const,
            edgeDistance: 8,
            bleedMargin: 12,
            width: 104,
            overflow: "truncate",
          },
          labelLine: { show: !manySlices, length: 10, length2: 10, maxSurfaceAngle: 80 },
          labelLayout: { hideOverlap: true },
          data: chartData.map((row) => ({
            name: String(row[chartXKey] ?? ""),
            value: toNumber(row[chartYKey]) ?? 0,
          })),
          emphasis: { scale: true, scaleSize: 6 },
        },
      ],
    };
  }

  if (effectiveChart === "SANKEY" && chartSeriesKey) {
    // Source and target values get their own nodes, so a value on both sides never forms a loop (ECharts rejects cycles).
    const flows = chartData
      .map((row) => ({
        source: `s|${String(row[chartXKey] ?? "Unspecified")}`,
        target: `t|${String(row[chartSeriesKey] ?? "Unspecified")}`,
        value: toNumber(row[chartYKey]) ?? 0,
      }))
      .filter((flow) => flow.value > 0);
    const nodeNames = [...new Set(flows.flatMap((flow) => [flow.source, flow.target]))];
    const nodeLabel = (name: string) => name.slice(2);
    return {
      ...common,
      tooltip: {
        ...TOOLTIP,
        trigger: "item",
        formatter: (raw: unknown) => {
          const p = raw as { dataType?: string; name?: string; data?: { source?: string; target?: string; value?: number } };
          return p.dataType === "edge" && p.data
            ? `${nodeLabel(p.data.source ?? "")} → ${nodeLabel(p.data.target ?? "")}<br/>${formatNumber(p.data.value)}`
            : nodeLabel(p.name ?? "");
        },
      },
      series: [
        {
          type: "sankey",
          top: topPad,
          bottom: 16,
          left: 16,
          right: 120,
          nodeGap: 10,
          nodeWidth: 14,
          draggable: false,
          emphasis: { focus: "adjacency" },
          lineStyle: { color: "gradient", opacity: 0.35, curveness: 0.5 },
          label: { fontSize: 12, color: CHART_INK, formatter: (p: { name: string }) => nodeLabel(p.name) },
          data: nodeNames.map((name) => ({ name })),
          links: flows,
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
    const heatLabels = xValues.map((value) => String(value ?? ""));
    const heatTilt = heatLabels.length > 6 || heatLabels.some((text) => text.length > 8);
    return {
      ...common,
      tooltip: { ...TOOLTIP, position: "top" },
      grid: { top: topPad, right: 24, bottom: heatTilt ? 124 : 92, left: 16, containLabel: true },
      xAxis: {
        type: "category",
        data: xValues.map((value) => String(value ?? "")),
        splitArea: { show: true },
        axisLine: AXIS_LINE,
        axisTick: { show: false },
        // every column keeps its name: long names are tilted and shortened rather than dropped
        axisLabel: { fontSize: 12, color: CHART_MUTED, hideOverlap: heatLabels.length > 24, width: 110, overflow: "truncate", rotate: heatTilt ? 30 : 0 },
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
        bottom: 10,
        itemWidth: 12,
        itemHeight: 140,
        text: [formatNumber(heatMax), formatNumber(heatMin)],
        textGap: 8,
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
  const showValueLabels = !multi && xValues.length <= 12 && !isScatter && !histogram;
  // Counts of one measure are labelled with their share of the total: "420 (60%)".
  const yTotal = chartData.reduce((sum, row) => sum + (toNumber(row[chartYKey]) ?? 0), 0);
  const showShare =
    !multi && !isLineFamily && isAdditiveMeasure(chartYKey) && yTotal > 0 && chartData.every((row) => (toNumber(row[chartYKey]) ?? 0) >= 0);
  const barText = (v: unknown) => (showShare ? shareText(toNumber(v as number | null), yTotal) : valueFmt(v));
  // Every chart names what it draws: the series, and on a histogram the Q1, median and Q3 lines as well.
  const legend = {
    bottom: 0,
    type: "scroll" as const,
    icon: "circle",
    itemWidth: 8,
    itemHeight: 8,
    ...(histogram
      ? {
          data: [
            yName,
            ...marks.map((m) => ({ name: m.name, icon: "path://M0,0L16,0L16,3L0,3Z", itemStyle: { color: markColor(m.name) } })),
          ],
        }
      : {}),
  };
  const labelText = xValues.map((value) => String(value ?? ""));
  const longestLabel = labelText.reduce((longest, text) => Math.max(longest, text.length), 0);
  // Long or many category labels are tilted so they never run into each other (or into the axis title below).
  const tiltLabels =
    !(isScatter && numericX) &&
    (xValues.length > 8 || (xValues.length >= 3 && longestLabel > 10) || longestLabel > 18);
  // Tilted labels name each category themselves, so the axis title would only crowd them: it is left out then.
  const bottomPad = 76 + (tiltLabels ? 26 : 0);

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
    // Room above the tallest value so its label never touches the axis title or the chart edge.
    boundaryGap: [0, "14%"] as [number, string],
  };

  if (isHorizontal && !isScatter) {
    return {
      ...common,
      tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: valueFmt },
      legend,
      grid: { top: topPad, right: 48, bottom: bottomPad - 8, left: 16, containLabel: true },
      xAxis: { ...valueAxis, name: yName, nameLocation: "middle", nameGap: 34, nameTextStyle: { color: CHART_MUTED, fontSize: 12 } },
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
            ? { show: true, position: "right" as const, fontSize: 12, color: CHART_INK, textBorderColor: "#ffffff", textBorderWidth: 3, formatter: (p: { value?: unknown }) => barText(p.value) }
            : undefined,
          labelLayout: { hideOverlap: true },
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
        label: showValueLabels && xValues.length <= 8
          ? { show: true, position: "top" as const, distance: 10, fontSize: 12, color: CHART_INK, textBorderColor: "#ffffff", textBorderWidth: 3, formatter: (p: { value?: unknown }) => valueFmt(p.value) }
          : undefined,
        labelLayout: { hideOverlap: true },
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
        ? { show: true, position: "top" as const, fontSize: 12, color: CHART_INK, textBorderColor: "#ffffff", textBorderWidth: 3, formatter: (p: { value?: unknown }) => barText(p.value) }
        : undefined,
      labelLayout: { hideOverlap: true },
      emphasis: { focus: "series" as const },
      ...(histogram
        ? {
            barCategoryGap: "0%",
            barMaxWidth: undefined,
            // as on the variable dictionary page: light bins, the bin holding the median in the darker blue
            data: data.map((value, i) => ({
              value,
              itemStyle: { color: i === marks.find((m) => m.name === "Median")?.index ? "#2a78d6" : "#86b6ef", borderColor: "#ffffff", borderWidth: 1 },
            })),
            markLine: {
              silent: true,
              symbol: "none",
              animation: false,
              data: marks.map((m) => ({
                xAxis: m.index,
                name: m.name,
                lineStyle: { color: markColor(m.name), type: "dashed" as const, width: 2 },
                label: { formatter: `${m.name}: ${m.at}`, fontSize: 11, color: CHART_INK, position: "end" as const },
              })),
            },
          }
        : {}),
    };
  });

  return {
    ...common,
    tooltip: { ...TOOLTIP, trigger: isScatter ? "item" : "axis", valueFormatter: valueFmt },
    legend,
    // a tilted first label reaches left of its category, so the plot starts further in
    grid: { top: topPad + 8, right: 24, bottom: bottomPad, left: tiltLabels ? 56 : 16, containLabel: true },
    xAxis: {
      type: isScatter && numericX ? "value" : "category",
      name: tiltLabels ? undefined : xName,
      nameLocation: "middle",
      nameGap: 36,
      nameTextStyle: { color: CHART_MUTED, fontSize: 12 },
      // points start inside the axis rather than on its edge, so the first and last labels are not cut off
      ...(isScatter && numericX ? {} : { boundaryGap: true }),
      data: isScatter && numericX ? undefined : labelText,
      axisLabel: {
        fontSize: 12,
        color: CHART_MUTED,
        // A name is never dropped to make room: tilting is tried first, dropping only with very many categories.
        hideOverlap: xValues.length > 24 || !tiltLabels,
        rotate: tiltLabels ? 30 : 0,
        ...(isScatter && numericX ? {} : { width: 110, overflow: "truncate" as const }),
      },
      axisLine: AXIS_LINE,
      axisTick: { show: false },
      splitLine: { show: false },
    } as EChartsOption["xAxis"],
    yAxis: {
      ...valueAxis,
      name: yName,
      nameLocation: "end",
      nameGap: 16,
      nameTextStyle: { color: CHART_MUTED, fontSize: 12, align: "left" },
    },
    // Empty line series that exist only so the legend can name the quartile lines the bars carry.
    series: [
      ...series,
      ...marks.map((m) => ({
        name: m.name,
        type: "line" as const,
        data: [],
        symbol: "none",
        lineStyle: { color: markColor(m.name), type: "dashed" as const, width: 2 },
        itemStyle: { color: markColor(m.name) },
      })),
    ],
  };
}
