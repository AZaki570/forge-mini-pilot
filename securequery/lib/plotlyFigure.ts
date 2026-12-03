import { isFrequencyTable, markColor, quartileMarks, shareText, sortedBins } from "./histogram";
import { isAdditiveMeasure } from "./chartRecommendations";
import type { Data, Layout } from "plotly.js";
import type { AnalysisResult, ChartKind } from "./types";

import {
  CHART_COLORS as COLORS,
  CHART_FONT,
  CHART_GRID,
  CHART_INK,
  CHART_MUTED,
  prettyLabel,
  resolveSeriesKey,
  toNumber as numericValue,
} from "./chartTheme";

function plotTitle(result: AnalysisResult) {
  return result.chartTitle
    ? {
        text: result.chartTitle,
        x: 0,
        xanchor: "left" as const,
        font: { size: 15, color: CHART_INK },
      }
    : undefined;
}

function buildKaplanMeierFigure(
  result: AnalysisResult,
): { data: Data[]; layout: Partial<Layout> } {
  const { chartData, chartXKey, chartYKey, chartSeriesKey } = result;
  const groups = chartSeriesKey
    ? [...new Set(chartData.map((row) => String(row[chartSeriesKey] ?? "Unspecified")))]
    : [""];
  const data: Data[] = [];
  const hasBounds = Boolean(result.chartLowerKey && result.chartUpperKey);

  groups.forEach((group, index) => {
    const rows = chartData
      .filter((row) => !chartSeriesKey || String(row[chartSeriesKey] ?? "Unspecified") === group)
      .map((row) => ({
        time: numericValue(row[chartXKey]),
        survival: numericValue(row[chartYKey]),
        lower: result.chartLowerKey ? numericValue(row[result.chartLowerKey]) : null,
        upper: result.chartUpperKey ? numericValue(row[result.chartUpperKey]) : null,
      }))
      .filter(
        (row): row is { time: number; survival: number; lower: number | null; upper: number | null } =>
          row.time !== null && row.survival !== null,
      )
      .sort((a, b) => a.time - b.time);
    const name = group || result.chartYLabel || chartYKey;
    const color = COLORS[index % COLORS.length]!;

    if (hasBounds) {
      data.push(
        {
          type: "scatter",
          mode: "lines",
          name,
          x: rows.map((row) => row.time),
          y: rows.map((row) => row.lower ?? row.survival),
          line: { color: "rgba(0,0,0,0)", width: 0, shape: "hv" },
          fill: "tozeroy",
          fillcolor: "rgba(0,0,0,0)",
          hoverinfo: "skip",
          showlegend: false,
        },
        {
          type: "scatter",
          mode: "lines",
          name,
          x: rows.map((row) => row.time),
          y: rows.map((row) => row.upper ?? row.survival),
          line: { color: "rgba(0,0,0,0)", width: 0, shape: "hv" },
          fill: "tonexty",
          fillcolor: `${color}22`,
          hoverinfo: "skip",
          showlegend: false,
        },
      );
    }

    data.push({
      type: "scatter",
      mode: "lines",
      name,
      x: rows.map((row) => row.time),
      y: rows.map((row) => row.survival),
      line: { color, width: 3, shape: "hv" },
      hovertemplate: "%{x}<br>%{y:.1%}<extra>%{fullData.name}</extra>",
    });
  });

  return {
    data,
    layout: {
      autosize: true,
      title: plotTitle(result),
      paper_bgcolor: "#ffffff",
      plot_bgcolor: "#ffffff",
      font: { family: CHART_FONT, size: 12, color: CHART_MUTED },
      margin: { l: 56, r: 24, t: result.chartTitle ? 56 : 28, b: groups.length > 1 && !legendLayout(groups).side ? 96 : 48, pad: 4 },
      showlegend: groups.length > 1,
      legend: legendLayout(groups).legend,
      hovermode: "x unified",
      xaxis: {
        title: { text: prettyLabel(result.chartXLabel ?? chartXKey), standoff: 12 },
        type: "linear",
        gridcolor: CHART_GRID,
        zeroline: false,
        automargin: true,
      },
      yaxis: {
        title: { text: prettyLabel(result.chartYLabel ?? chartYKey), standoff: 12 },
        range: [0, 1],
        tickformat: ".0%",
        gridcolor: CHART_GRID,
        zeroline: false,
        automargin: true,
      },
    },
  };
}

function buildForestFigure(result: AnalysisResult): { data: Data[]; layout: Partial<Layout> } {
  const { chartData, chartXKey, chartYKey, chartSeriesKey } = result;
  const lowerKey = result.chartLowerKey;
  const upperKey = result.chartUpperKey;
  if (!lowerKey || !upperKey) return { data: [], layout: {} };

  const rows = chartData.flatMap((row) => {
    const estimate = numericValue(row[chartXKey]);
    const lower = numericValue(row[lowerKey]);
    const upper = numericValue(row[upperKey]);
    const labelValue = row[chartYKey];
    if (estimate === null || lower === null || upper === null || labelValue === null || labelValue === undefined) {
      return [];
    }
    const group = chartSeriesKey ? String(row[chartSeriesKey] ?? "Unspecified") : "";
    return [{ estimate, lower, upper, label: String(labelValue), group }];
  });
  if (rows.length === 0) return { data: [], layout: {} };
  const groups = chartSeriesKey ? [...new Set(rows.map((row) => row.group))] : [""];
  const data: Data[] = groups.map((group, index) => {
    const groupRows = rows.filter((row) => row.group === group);
    const points = groupRows.map((row) => ({
      ...row,
      category: row.group ? `${row.label} · ${row.group}` : row.label,
    }));
    return {
      type: "scatter",
      mode: "markers",
      name: group || prettyLabel(result.chartXLabel ?? chartXKey),
      x: points.map((point) => point.estimate),
      y: points.map((point) => point.category),
      customdata: points.map((point) => [point.lower, point.upper]),
      error_x: {
        type: "data",
        symmetric: false,
        array: points.map((point) => point.upper - point.estimate),
        arrayminus: points.map((point) => point.estimate - point.lower),
        visible: true,
        color: COLORS[index % COLORS.length],
        thickness: 1.5,
        width: 4,
      },
      marker: { color: COLORS[index % COLORS.length], size: 9, line: { color: "#fff", width: 1 } },
      hovertemplate: `${prettyLabel(result.chartYLabel ?? chartYKey)}: %{y}<br>${prettyLabel(result.chartXLabel ?? chartXKey)}: %{x}<br>CI: %{customdata[0]}–%{customdata[1]}<extra>%{fullData.name}</extra>`,
    };
  });
  const labels = rows.map((row) => row.group ? `${row.label} · ${row.group}` : row.label);
  const estimateValues = rows.flatMap((row) => [row.lower, row.upper]);
  if (result.chartReferenceValue !== undefined) estimateValues.push(result.chartReferenceValue);
  const min = Math.min(...estimateValues);
  const max = Math.max(...estimateValues);
  const padding = (max - min) * 0.06 || Math.abs(min || 1) * 0.06;
  const axisRange: [number, number] = result.chartLogScale
    ? [Math.log10(Math.max(Number.MIN_VALUE, min)) - 0.04, Math.log10(max) + 0.04]
    : [min - padding, max + padding];

  return {
    data,
    layout: {
      autosize: true,
      title: plotTitle(result),
      paper_bgcolor: "#ffffff",
      plot_bgcolor: "#ffffff",
      font: { family: CHART_FONT, size: 12, color: CHART_MUTED },
      margin: { l: 24, r: 24, t: result.chartTitle ? 56 : 28, b: groups.length > 1 && !legendLayout(groups).side ? 96 : 48, pad: 4 },
      showlegend: groups.length > 1,
      legend: legendLayout(groups).legend,
      hoverlabel: { bgcolor: "#ffffff", bordercolor: "#e6e4eb", font: { color: CHART_INK, size: 12 } },
      xaxis: {
        title: { text: prettyLabel(result.chartXLabel ?? chartXKey), standoff: 12 },
        type: result.chartLogScale ? "log" : "linear",
        range: axisRange,
        gridcolor: CHART_GRID,
        zeroline: false,
        automargin: true,
      },
      yaxis: {
        title: { text: prettyLabel(result.chartYLabel ?? chartYKey), standoff: 12 },
        type: "category",
        categoryorder: "array",
        categoryarray: labels,
        autorange: "reversed",
        gridcolor: CHART_GRID,
        zeroline: false,
        automargin: true,
      },
      shapes:
        result.chartReferenceValue === undefined
          ? []
          : [
              {
                type: "line",
                xref: "x",
                yref: "paper",
                x0: result.chartReferenceValue,
                x1: result.chartReferenceValue,
                y0: 0,
                y1: 1,
                line: { color: CHART_MUTED, width: 1, dash: "dash" },
              },
            ],
    },
  };
}

/** Map SQL result rows and chart metadata to a Plotly figure. */
/**
 * Where the legend goes. A few short names fit in one row under the plot. Many or long names would wrap into a stack
 * that runs into the axis title and off the bottom of the chart, so they go in a column to the right of the plot,
 * where Plotly widens the margin to fit them.
 */
function legendLayout(names: string[]): { legend: Partial<Layout["legend"]>; side: boolean } {
  const side = names.length > 4 || names.reduce((total, name) => total + name.length, 0) > 48;
  return {
    side,
    legend: side
      ? { orientation: "v", x: 1.02, xanchor: "left", y: 1, yanchor: "top" }
      : { orientation: "h", y: -0.34, x: 0.5, xanchor: "center", yanchor: "top" },
  };
}

export function buildPlotlyFigure(
  result: AnalysisResult,
  chartKind: ChartKind,
): { data: Data[]; layout: Partial<Layout> } {
  if (chartKind === "KAPLAN_MEIER") return buildKaplanMeierFigure(result);
  if (chartKind === "FOREST") return buildForestFigure(result);

  const { chartXKey, chartYKey } = result;
  // A histogram is a frequency table drawn as touching bars along the number line, with Q1, median and Q3 marked.
  const histogram =
    chartKind === "HISTOGRAM" && !result.chartSeriesKey && isFrequencyTable(result.chartData, chartXKey, chartYKey);
  const chartData = histogram ? sortedBins(result.chartData, chartXKey) : result.chartData;
  const marks = histogram ? quartileMarks(chartData, chartXKey, chartYKey) : [];
  // A heatmap needs its series even when every x value occurs once (it is then a sparse grid, not a bar).
  const chartSeriesKey = chartKind === "HEATMAP" || chartKind === "SANKEY" ? result.chartSeriesKey : resolveSeriesKey(result);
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
  const numericX = chartData.every(
    (row) => numericValue(row[chartXKey]) !== null,
  );
  const title = plotTitle(result);
  const xName = prettyLabel(result.chartXLabel ?? chartXKey);
  const yName = prettyLabel(result.chartYLabel ?? chartYKey);
  const data: Data[] = [];
  const isHorizontal = effectiveChart === "HORIZONTAL_BAR";
  const isStacked =
    effectiveChart === "STACKED_BAR";
  const isArea = effectiveChart === "AREA";

  if (effectiveChart === "SANKEY" && chartSeriesKey) {
    // Source and target values are separate nodes, so a value on both sides never forms a loop.
    const flows = chartData
      .map((row) => ({
        s: String(row[chartXKey] ?? "Unspecified"),
        t: String(row[chartSeriesKey] ?? "Unspecified"),
        v: numericValue(row[chartYKey]) ?? 0,
      }))
      .filter((flow) => flow.v > 0);
    const sources = [...new Set(flows.map((flow) => flow.s))];
    const targets = [...new Set(flows.map((flow) => flow.t))];
    data.push({
      type: "sankey",
      orientation: "h",
      node: {
        label: [...sources, ...targets],
        color: [...sources, ...targets].map((_, i) => COLORS[i % COLORS.length]),
        pad: 14,
        thickness: 14,
        line: { color: "#fff", width: 1 },
      },
      link: {
        source: flows.map((flow) => sources.indexOf(flow.s)),
        target: flows.map((flow) => sources.length + targets.indexOf(flow.t)),
        value: flows.map((flow) => flow.v),
        color: "rgba(78,42,132,0.18)",
      },
    } as unknown as Data);
  } else if (effectiveChart === "HEATMAP" && chartSeriesKey) {
    const z = groups.map((group) => {
      const groupRows = chartData.filter(
        (row) => String(row[chartSeriesKey] ?? "Unspecified") === group,
      );
      return xValues.map((x) => {
        const row = groupRows.find((candidate) => candidate[chartXKey] === x);
        // Keep absent pairs visually blank rather than inventing a zero value.
        return numericValue(row?.[chartYKey]);
      });
    });
    data.push({
      type: "heatmap",
      x: xValues.map((value) => String(value ?? "")),
      y: groups,
      z,
      colorscale: [
        [0, "#eaf2fc"],
        [0.5, "#86b6ef"],
        [1, "#1f4f8f"],
      ],
      xgap: 2,
      ygap: 2,
      hovertemplate: "%{y} · %{x}<br>%{z}<extra></extra>",
    });
  } else if (effectiveChart === "PIE" || effectiveChart === "DONUT") {
    // The legend already names the slices; with many or long names it sits beside the pie and the slices show only their share.
    const sliceNames = chartData.map((row) => String(row[chartXKey] ?? ""));
    data.push({
      type: "pie",
      hole: effectiveChart === "DONUT" ? 0.55 : 0,
      labels: chartData.map((row) => String(row[chartXKey] ?? "")),
      values: chartData.map((row) => numericValue(row[chartYKey]) ?? 0),
      marker: { colors: COLORS, line: { color: "#fff", width: 2 } },
      textinfo: legendLayout(sliceNames).side ? "percent" : "label+percent",
      hovertemplate: "%{label}<br>%{value}<extra></extra>",
    });
  } else {
    const scatter = effectiveChart === "SCATTER";
    const line = effectiveChart === "LINE" || effectiveChart === "AREA";
    groups.forEach((group, index) => {
      const groupRows = chartSeriesKey
        ? chartData.filter(
            (row) => String(row[chartSeriesKey] ?? "Unspecified") === group,
          )
        : chartData;
      const traceName = group || result.chartYLabel || chartYKey;

      if (scatter) {
        data.push({
          type: "scatter",
          mode: "markers",
          name: traceName,
          x: groupRows.map((row) =>
            numericX ? numericValue(row[chartXKey]) : row[chartXKey],
          ),
          y: groupRows.map((row) => numericValue(row[chartYKey])),
          marker: { color: COLORS[index % COLORS.length], size: 8 },
        });
        return;
      }

      const yVals = xValues.map((x) => {
        const row = groupRows.find((candidate) => candidate[chartXKey] === x);
        return numericValue(row?.[chartYKey]);
      });

      if (isHorizontal) {
        data.push({
          type: "bar",
          name: traceName,
          orientation: "h",
          y: xValues,
          x: yVals,
          marker: { color: COLORS[index % COLORS.length], cornerradius: 6 },
        });
        return;
      }

      const color = COLORS[index % COLORS.length];
      if (line) {
        data.push({
          type: "scatter",
          name: traceName,
          x: xValues,
          y: yVals,
          mode: isArea ? "lines" : "lines+markers",
          fill: isArea ? "tozeroy" : undefined,
          fillcolor: isArea ? `${color}33` : undefined,
          line: { color, width: 3, shape: "spline", smoothing: 0.6 },
          marker: { color, size: 8, line: { color: "#fff", width: 2 } },
        });
        return;
      }
      const labelled = groups.length === 1 && xValues.length <= 12 && !histogram;
      // Counts of one measure are labelled with their share of the total: "420 (60%)".
      const total = yVals.reduce<number>((sum, v) => sum + (v ?? 0), 0);
      const shares =
        groups.length === 1 && isAdditiveMeasure(chartYKey) && total > 0 && yVals.every((v) => (v ?? 0) >= 0);
      data.push({
        type: "bar",
        name: traceName,
        x: xValues,
        y: yVals,
        marker: { color, cornerradius: 6 },
        text: labelled ? yVals.map((v) => (shares ? shareText(v, total) : v === null ? "" : String(+v.toFixed(2)))) : undefined,
        textposition: labelled ? "outside" : undefined,
        cliponaxis: false,
      });
    });
  }

  // The quartile lines get legend entries of their own (a trace with no points, drawn only in the legend).
  marks.forEach((m) => {
    data.push({
      type: "scatter", mode: "lines", x: [null], y: [null], name: m.name, hoverinfo: "skip",
      line: { color: markColor(m.name), width: 2, dash: "dash" },
    } as Data);
  });

  const gridColor = CHART_GRID;
  const layout: Partial<Layout> = {
    autosize: true,
    title,
    paper_bgcolor: "#ffffff",
    plot_bgcolor: "#ffffff",
    colorway: COLORS,
    font: { family: CHART_FONT, size: 12, color: CHART_MUTED },
    margin: { l: 16, r: 24, t: title ? 56 : 28, b: 16, pad: 4 },
    showlegend:
      effectiveChart !== "HEATMAP" &&
      effectiveChart !== "SANKEY",
    legend: legendLayout(effectiveChart === "PIE" || effectiveChart === "DONUT" ? xValues.map((v) => String(v ?? "")) : [...groups, ...marks.map((m) => m.name)]).legend,
    hoverlabel: { bgcolor: "#ffffff", bordercolor: "#e6e4eb", font: { color: CHART_INK, size: 12 } },
    hovermode: effectiveChart === "SCATTER" ? "closest" : "x unified",
    barmode: isStacked ? "stack" : "group",
    bargap: histogram ? 0 : 0.35,
    // Q1, median and Q3 sit on the bar that holds them (a category axis counts its bars from 0)
    shapes: marks.map((m) => ({
      type: "line" as const, xref: "x" as const, yref: "paper" as const, x0: m.index, x1: m.index, y0: 0, y1: 1,
      line: { color: markColor(m.name), width: 2, dash: "dash" as const },
    })),
    annotations: marks.map((m) => ({
      x: m.index, xref: "x" as const, y: 1, yref: "paper" as const, text: `${m.name}: ${m.at}`,
      showarrow: false, yanchor: "bottom" as const, font: { size: 11, color: CHART_INK },
    })),
    xaxis: {
      title: { text: isHorizontal ? yName : xName, standoff: 12 },
      type:
        effectiveChart === "HEATMAP"
          ? "category"
          : isHorizontal
            ? "linear"
            : effectiveChart === "SCATTER" && numericX
              ? "linear"
              : "category",
      showgrid: !!isHorizontal,
      gridcolor: gridColor,
      linecolor: "#d1d5db",
      zeroline: false,
      ticks: "",
      automargin: true,
    },
    yaxis: {
      title: { text: isHorizontal ? xName : yName, standoff: 12 },
      rangemode: "tozero",
      gridcolor: gridColor,
      zeroline: false,
      ticks: "",
      automargin: true,
      autorange: isHorizontal ? "reversed" : undefined,
      type:
        effectiveChart === "HEATMAP" || isHorizontal
          ? "category"
          : effectiveChart === "SCATTER" && numericX
            ? "linear"
            : undefined,
    },
  };
  return { data, layout };
}
