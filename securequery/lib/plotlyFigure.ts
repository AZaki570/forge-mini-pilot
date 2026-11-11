import type { Data, Layout } from "plotly.js";
import type { AnalysisResult, ChartKind } from "./types";

const COLORS = ["#2A78D6", "#EB6834", "#1BAF7A", "#EDA100", "#E87BA4", "#6250D6", "#9B9A94"];

function numericValue(value: string | number | null | undefined): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string" || !value.trim()) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** Map SQL result rows and chart metadata to a Plotly figure. */
export function buildPlotlyFigure(
  result: AnalysisResult,
  chartKind: ChartKind,
): { data: Data[]; layout: Partial<Layout> } {
  const { chartData, chartXKey, chartYKey, chartSeriesKey } = result;
  const effectiveChart = chartKind === "PIE" && chartSeriesKey ? "BAR" : chartKind;
  const xValues = [...new Set(chartData.map((row) => row[chartXKey]))];
  const groups = chartSeriesKey
    ? [...new Set(chartData.map((row) => String(row[chartSeriesKey] ?? "Unspecified")))]
    : [""];
  const numericX = chartData.every(
    (row) => numericValue(row[chartXKey]) !== null,
  );
  const title = result.chartTitle ? { text: result.chartTitle } : undefined;
  const data: Data[] = [];

  if (effectiveChart === "PIE") {
    data.push({
      type: "pie",
      hole: 0.45,
      labels: chartData.map((row) => String(row[chartXKey] ?? "")),
      values: chartData.map((row) => numericValue(row[chartYKey]) ?? 0),
      marker: { colors: COLORS },
      textinfo: "label+percent",
      hovertemplate: "%{label}<br>%{value}<extra></extra>",
    });
  } else {
    const scatter = effectiveChart === "SCATTER";
    const line = effectiveChart === "LINE";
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

      const trace = {
        type: line ? ("scatter" as const) : ("bar" as const),
        name: traceName,
        x: xValues,
        y: xValues.map((x) => {
          const row = groupRows.find((candidate) => candidate[chartXKey] === x);
          return numericValue(row?.[chartYKey]);
        }),
        marker: {
          color:
            !line && groups.length === 1
              ? xValues.map((_, valueIndex) => COLORS[valueIndex % COLORS.length])
              : COLORS[index % COLORS.length],
        },
      };
      if (line) {
        data.push({
          ...trace,
          type: "scatter",
          mode: "lines+markers",
          line: { color: COLORS[index % COLORS.length], width: 2 },
        });
      } else {
        data.push(trace);
      }
    });
  }

  const layout: Partial<Layout> = {
    autosize: true,
    title,
    paper_bgcolor: "#ffffff",
    plot_bgcolor: "#ffffff",
    font: { family: "Geist, system-ui, sans-serif", size: 11, color: "#3d3a45" },
    margin: { l: 58, r: 18, t: title ? 44 : 20, b: 48 },
    showlegend: groups.length > 1 || effectiveChart === "PIE",
    legend: { orientation: "h", y: -0.2 },
    hovermode: effectiveChart === "SCATTER" ? "closest" : "x unified",
    barmode: "group",
    xaxis: {
      title: { text: result.chartXLabel ?? chartXKey },
      type: effectiveChart === "SCATTER" && numericX ? "linear" : "category",
      showgrid: false,
      automargin: true,
    },
    yaxis: {
      title: { text: result.chartYLabel ?? chartYKey },
      rangemode: "tozero",
      gridcolor: "#e5e7eb",
      automargin: true,
    },
  };
  return { data, layout };
}
