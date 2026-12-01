import { mapHowComputed } from "./howComputed";
import { mapReused } from "./reused";
import { pickRecommendedCharts } from "./chartRecommendations";
import type { AnalysisResult, ChartKind, ChartViewSpec, CrossCheckResult, PrepIssue } from "./types";

/** JSON shape returned by FastAPI `SQLAgentOutput`. */
export interface FinalResultPayload {
  status: "success" | "error" | "clarification_required";
  question: string;
  task_type?: "both" | null;
  answer?: {
    type: string;
    title: string;
    summary?: string | null;
    value?: string | number | boolean | null;
    display_value?: string | null;
  } | null;
  data?: {
    columns: { key: string; label: string; data_type: string }[];
    rows: Record<string, unknown>[];
    row_count: number;
    truncated: boolean;
  } | null;
  /** Set when the charts need the table reshaped (one row per measure); the charts' axes name its columns. */
  /** True when the question named the chart: only that chart was made, with no other kinds offered. */
  chart_requested?: boolean;
  chart_data?: {
    columns: { key: string; label: string; data_type: string }[];
    rows: Record<string, unknown>[];
  } | null;
  presentation?: AgentPresentationPayload | null;
  presentations?: AgentPresentationPayload[] | null;
  metadata?: {
    sql?: string | null;
    visualization_sql?: string | null;
    tables_used?: string[];
    assumptions?: string[];
    verified?: boolean;
    cross_check?: CrossCheckResult | null;
    answer_id?: string | null;
    /** How the answer was computed (see lib/howComputed.ts). */
    how_computed?: unknown;
    /** Set when the answer was reused from the store (see lib/reused.ts). */
    reused?: unknown;
  } | null;
  error?: string | null;
  clarification_question?: string | null;
  /** A question with several parts: each part answered and cross-checked on its own. */
  parts?: FinalResultPayload[] | null;
}

export interface AgentPresentationPayload {
  type: string;
  x_axis?: string | null;
  y_axis?: string | null;
  color_series?: string | null;
  lower_bound?: string | null;
  upper_bound?: string | null;
  reference_value?: number | null;
  log_scale?: boolean;
  /** "model" when the visualization agent chose it; "inferred" for the data-based fallback. */
  source?: "model" | "inferred" | null;
  python_code?: string | null;
  python_code_seaborn?: string | null;
  /** The server left the scripts out of the response; the Python tab asks for them. */
  code_on_demand?: boolean;
  x_label?: string | null;
  y_label?: string | null;
  color_label?: string | null;
  title?: string | null;
  description?: string | null;
}

export type ModelProvider = "azure" | "llama_cpp";

export interface ModelSelection {
  provider: ModelProvider;
  label: string;
  configured: boolean;
  missing: string[];
}

export interface ModelConnectionStatus {
  provider: ModelProvider | "unknown";
  label?: string;
  status: "connected" | "not_configured" | "failed" | "unavailable";
  message: string;
  missing: string[];
}

export async function getModelSelection(): Promise<ModelSelection> {
  const response = await fetch("/api/agent/model", { cache: "no-store" });
  if (!response.ok) throw new Error("Could not read the selected model");
  return (await response.json()) as ModelSelection;
}

export async function selectModelProvider(
  provider: ModelProvider,
): Promise<ModelSelection> {
  const response = await fetch("/api/agent/model", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ provider }),
    cache: "no-store",
  });
  if (!response.ok) throw new Error("Could not switch model providers");
  return (await response.json()) as ModelSelection;
}

export async function testModelConnection(): Promise<ModelConnectionStatus> {
  const response = await fetch("/api/agent/model/test", {
    method: "POST",
    cache: "no-store",
  });
  return (await response.json()) as ModelConnectionStatus;
}

export interface AgentQueryResponse {
  result: FinalResultPayload;
  /** The scope the server actually applied (absent from servers that predate scoping). */
  scope?: { column: string; id: string } | null;
}

function presentationToChart(presentation?: FinalResultPayload["presentation"]): ChartKind {
  const t = presentation?.type;
  if (t === "line") return "LINE";
  if (t === "pie") return "PIE";
  if (t === "scatter") return "SCATTER";
  if (t === "area") return "AREA";
  if (t === "stacked_bar") return "STACKED_BAR";
  if (t === "horizontal_bar") return "HORIZONTAL_BAR";
  if (t === "heatmap") return "HEATMAP";
  if (t === "sankey") return "SANKEY";
  if (t === "histogram") return "HISTOGRAM";
  if (t === "kaplan_meier") return "KAPLAN_MEIER";
  if (t === "forest") return "FOREST";
  if (t === "bar") return "BAR";
  return "BAR";
}

function buildChartView(
  presentation: NonNullable<FinalResultPayload["presentation"]>,
  tableColumns: string[],
  chartData: Record<string, string | number | null>[],
  withAlternatives = false,
): ChartViewSpec | null {
  const t = presentation.type ?? "";
  if (
    ![
      "bar",
      "line",
      "pie",
      "scatter",
      "area",
      "stacked_bar",
      "horizontal_bar",
      "heatmap",
      "sankey",
      "histogram",
      "kaplan_meier",
      "forest",
    ].includes(t)
  ) {
    return null;
  }
  let requested = presentationToChart(presentation);
  if (requested === "PIE" && presentation.color_series) requested = "BAR";
  const xKey = presentation.x_axis ?? tableColumns[0] ?? "x";
  const yKey =
    presentation.y_axis ?? tableColumns.find((c) => c !== xKey) ?? tableColumns[0] ?? "y";
  const seriesKey = presentation.color_series ?? undefined;
  const compatibleCharts = pickRecommendedCharts({
    primaryKind: requested,
    chartData,
    chartXKey: xKey,
    chartYKey: yKey,
    chartSeriesKey: seriesKey,
  });
  // Each chart the server sends is one tab and is drawn as the kind it chose. Only when the server sent a single chart
  // does the data-shape ranking add the other kinds as switchable alternatives; with several tabs the alternatives
  // would repeat what the other tabs already show (four tabs of four kinds each is sixteen charts).
  // (A lone fallback guess is only a hint, so the data shape leads in that case.)
  const leading =
    compatibleCharts.includes(requested) && !(withAlternatives && presentation.source === "inferred")
      ? requested
      : (compatibleCharts[0] ?? requested);
  return {
    chartKind: leading,
    compatibleCharts: withAlternatives ? [leading, ...compatibleCharts.filter((k) => k !== leading)] : [leading],
    chartXKey: xKey,
    chartYKey: yKey,
    chartSeriesKey: seriesKey,
    chartLowerKey: presentation.lower_bound ?? undefined,
    chartUpperKey: presentation.upper_bound ?? undefined,
    chartReferenceValue: presentation.reference_value ?? undefined,
    chartLogScale: presentation.log_scale ?? undefined,
    chartXLabel: presentation.x_label ?? undefined,
    chartYLabel: presentation.y_label ?? undefined,
    chartTitle: presentation.title ?? undefined,
    chartDescription: presentation.description ?? undefined,
    pythonCode: presentation.python_code ?? undefined,
    pythonCodeSeaborn: presentation.python_code_seaborn ?? undefined,
    pythonKind: presentation.python_code || presentation.python_code_seaborn ? requested : undefined,
    presentationSpec:
      presentation.python_code || presentation.python_code_seaborn || presentation.code_on_demand
        ? { ...presentation }
        : undefined,
  };
}

export function mapAgentResultToAnalysis(
  payload: FinalResultPayload,
  question: string,
  isPart = false,
): AnalysisResult {
  const id = `agent-${Date.now()}`;
  const data = payload.data;
  const presentation = payload.presentation;
  const answer = payload.answer;
  const meta = payload.metadata;
  const crossCheck = meta?.cross_check ?? null;
  // A disagreed answer must never show a number, table or chart, even if one was sent.
  const disagreed = crossCheck?.status === "disagreed";

  const toCells = (rows: Record<string, unknown>[]) =>
    rows.map((row) => {
      const out: Record<string, string | number | null> = {};
      for (const [k, v] of Object.entries(row)) {
        out[k] =
          typeof v === "number" || typeof v === "string"
            ? v
            : v === null || v === undefined
              ? null
              : String(v);
      }
      return out;
    });
  // The answer table is always the query's own result. The charts draw `chart_data` when the server reshaped it.
  const answerRows = toCells(disagreed ? [] : data?.rows ?? []);
  const reshaped = !disagreed && payload.chart_data && payload.chart_data.rows.length > 0 ? payload.chart_data : null;
  const chartData = reshaped ? toCells(reshaped.rows) : answerRows;
  const chartColumns = reshaped ? reshaped.columns.map((c) => c.key) : null;

  const tableColumns = disagreed
    ? []
    : (data?.columns.map((c) => c.key) ??
      (answer?.value !== undefined && answer.value !== null ? ["Answer"] : []));
  const tableRows: Record<string, string | number>[] = answerRows.map((row) => {
    const out: Record<string, string | number> = {};
    for (const [key, value] of Object.entries(row)) out[key] = value ?? "";
    return out;
  });
  if (!disagreed && tableRows.length === 0 && answer?.value !== undefined && answer.value !== null) {
    tableRows.push({ Answer: String(answer.display_value ?? answer.value) });
  }

  const fromList = Array.isArray(payload.presentations) ? payload.presentations : null;
  const rawPresentations = (
    fromList && fromList.length > 0
      ? fromList
      : presentation
        ? [presentation]
        : []
  ).filter(Boolean) as NonNullable<FinalResultPayload["presentation"]>[];

  // Every chart the server sends is shown, including those of a small result (the server fills every table answer to
  // four different charts). lib/chartUsefulness.ts is no longer applied here.
  const chartViews: ChartViewSpec[] = rawPresentations
    .map((p) => buildChartView(p, chartColumns ?? tableColumns, chartData, rawPresentations.length === 1 && !payload.chart_requested))
    .filter((v): v is ChartViewSpec => v !== null)
    // One chart of each type: the buttons are named by type, so a second bar chart would repeat the first.
    .filter((view, i, all) => all.findIndex((other) => other.chartKind === view.chartKind) === i);

  const primary = chartViews[0];
  const xKey = primary?.chartXKey ?? presentation?.x_axis ?? tableColumns[0] ?? "x";
  const yKey =
    primary?.chartYKey ??
    presentation?.y_axis ??
    tableColumns.find((c) => c !== xKey) ??
    tableColumns[0] ??
    "y";

  const headline =
    payload.status === "error"
      ? payload.error ?? "Query failed"
      : payload.status === "clarification_required"
        ? "I need a little more detail"
        : primary?.chartTitle ?? presentation?.title ?? answer?.title ?? "Query result";

  const interpretation = disagreed
    ? (crossCheck?.reason ?? "Two independent checks did not agree.")
    : payload.status === "error"
      ? (payload.error ?? "The SQL agent returned an error.")
      : payload.status === "clarification_required"
        ? (payload.clarification_question ?? "")
        : uniqueSentences([
            answer?.summary,
            primary?.chartDescription ?? presentation?.description,
          ]);

  const assumptions = disagreed || payload.status !== "success"
    ? []
    : dedupeAgainst(meta?.assumptions ?? [], interpretation);

  const kpis: AnalysisResult["kpis"] = [
    {
      label: "Status",
      value: payload.status,
      sub: meta?.verified ? "verified" : "unverified",
    },
    {
      label: "Rows",
      value: String(data?.row_count ?? 0),
      sub: data?.truncated ? "truncated" : "full",
    },
    {
      label: "Tables",
      value: String(meta?.tables_used?.length ?? 0),
      sub: meta?.tables_used?.join(", ") || "—",
    },
    {
      label: "Answer",
      value: disagreed ? "—" : answer?.display_value ?? answer?.value?.toString() ?? "—",
      sub: answer?.type ?? "—",
    },
  ];

  // Each part goes through the same mapping, so a part that failed its check keeps no table or chart. Parts do not nest.
  const parts: AnalysisResult[] = isPart
    ? []
    : (Array.isArray(payload.parts) ? payload.parts : [])
        .filter(Boolean)
        .map((part) => mapAgentResultToAnalysis(part, part.question || question, true));

  const hasChart =
    payload.status === "success" && chartViews.length > 0 && chartData.length > 0;
  const taskType = "both" as const;

  const chartKind = primary?.chartKind ?? "BAR";
  const compatibleCharts = hasChart ? primary?.compatibleCharts ?? [] : [];

  return {
    id,
    question,
    headline,
    interpretation,
    clarification: payload.status === "clarification_required" ? true : undefined,
    assumptions: assumptions.length ? assumptions : undefined,
    howComputed: disagreed || payload.status !== "success" ? undefined : mapHowComputed(meta?.how_computed),
    reused: disagreed || payload.status !== "success" ? undefined : mapReused(meta?.reused),
    kpis,
    chartKind,
    compatibleCharts,
    chartXKey: xKey,
    chartYKey: yKey,
    chartSeriesKey: primary?.chartSeriesKey ?? presentation?.color_series ?? undefined,
    chartLowerKey: primary?.chartLowerKey ?? presentation?.lower_bound ?? undefined,
    chartUpperKey: primary?.chartUpperKey ?? presentation?.upper_bound ?? undefined,
    chartReferenceValue:
      primary?.chartReferenceValue ?? presentation?.reference_value ?? undefined,
    chartLogScale: primary?.chartLogScale ?? presentation?.log_scale ?? undefined,
    chartXLabel: primary?.chartXLabel ?? presentation?.x_label ?? undefined,
    chartYLabel: primary?.chartYLabel ?? presentation?.y_label ?? undefined,
    chartTitle: primary?.chartTitle ?? presentation?.title ?? undefined,
    chartDescription: primary?.chartDescription ?? presentation?.description ?? undefined,
    pythonCode: primary?.pythonCode,
    pythonCodeSeaborn: primary?.pythonCodeSeaborn,
    pythonKind: primary?.pythonKind,
    presentationSpec: primary?.presentationSpec,
    chartViews: chartViews.length > 1 ? chartViews : undefined,
    taskType,
    chartData,
    tableColumns,
    tableRows,
    sql: [meta?.sql, meta?.visualization_sql]
      .filter(Boolean)
      .map((sql, index) => `${index === 0 ? "-- Answer query" : "-- Chart data query"}\n${sql}`)
      .join("\n\n") || "-- no sql returned",
    crossCheck,
    answerSql: meta?.sql ?? null,
    answerId: meta?.answer_id ?? null,
    parts: parts.length > 0 ? parts : undefined,
    methodology: {
      testName: "SQL agent (LangGraph)",
      testStatistic: meta?.verified ? "executed" : "—",
      degreesOfFreedom: "—",
      variableRoles: meta?.assumptions?.join("; ") || "See agent assumptions",
    },
  };
}

/**
 * Shown when the checked answer could not be produced (service down, dropped stream).
 * Never falls back to an unchecked calculation: no number, table or chart.
 */
export function agentUnavailableResult(question: string): AnalysisResult {
  return {
    id: `unavailable-${Date.now()}`,
    question,
    headline: "I couldn't get a checked answer",
    interpretation:
      "The analysis service didn't respond, so no numbers are shown. Please try again in a moment.",
    kpis: [
      { label: "Status", value: "—", sub: "not checked" },
      { label: "Rows", value: "—" },
      { label: "Tables", value: "—" },
      { label: "Answer", value: "—" },
    ],
    chartKind: "BAR",
    compatibleCharts: [],
    chartXKey: "x",
    chartYKey: "y",
    chartData: [],
    tableColumns: [],
    tableRows: [],
    sql: "-- no sql returned",
    crossCheck: { status: "not_checked", reason: null, rounds: 0 },
    methodology: {
      testName: "SQL agent (LangGraph)",
      testStatistic: "—",
      degreesOfFreedom: "—",
      variableRoles: "—",
    },
  };
}

/** Thumbs up/down is only offered on answers both checks agreed on (the server gave them an id). */
export function canRate(result: AnalysisResult): boolean {
  return result.crossCheck?.status === "agreed" && Boolean(result.answerId);
}

/**
 * Thumbs up saves a verified example; thumbs down goes to the data team.
 * Sends only the server's answer id: the server decides what was checked.
 */
export async function sendFeedback(input: {
  answerId: string;
  rating: "up" | "down";
  note?: string | null;
}): Promise<boolean> {
  try {
    const res = await fetch("/api/agent/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answer_id: input.answerId, rating: input.rating, note: input.note ?? null }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

/** Saves the question, reason and SQL for the data team. Never sends result rows. */
export async function sendDataTeamReport(input: {
  question: string;
  reason: string | null;
  sql: string | null;
}): Promise<boolean> {
  try {
    const res = await fetch("/api/agent/data-team-report", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: input.question, reason: input.reason, sql: input.sql }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export interface AgentMountResponse {
  dataset_id: string;
  table_name: string;
  row_count: number;
  column_count: number;
  confirmation_required?: boolean;
  issues?: PrepIssue[];
  applied_issue_ids?: string[];
  /** What the data dictionary leaves unsaid (the agents skip the related checks instead of guessing). */
  dictionary_notes?: string[];
}

export async function mountAgentDataset(
  input: {
    datasetId: string;
    cohortFileName: string;
    dictionaryFileName: string;
    cohortCsv: string;
    dictionaryCsv: string;
    confirmIssues?: boolean;
    acceptedIssueIds?: string[];
  },
): Promise<AgentMountResponse> {
  const res = await fetch("/api/agent/datasets/mount", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      dataset_id: input.datasetId,
      cohort_file_name: input.cohortFileName,
      dictionary_file_name: input.dictionaryFileName,
      cohort_csv: input.cohortCsv,
      dictionary_csv: input.dictionaryCsv,
      confirm_issues: input.confirmIssues ?? false,
      accepted_issue_ids: input.acceptedIssueIds ?? [],
    }),
  });
  const body = (await res.json()) as AgentMountResponse & { detail?: string };
  if (!res.ok) {
    throw new Error(body.detail ?? `Dataset mount failed (${res.status})`);
  }
  return body;
}

export async function querySqlAgent(
  datasetId: string,
  question: string,
  conversationHistory?: ConversationTurnPayload[],
): Promise<AnalysisResult> {
  return querySqlAgentStream(datasetId, question, () => {}, conversationHistory);
}

export interface ConversationTurnPayload {
  role: "user" | "assistant";
  content: string;
}

/** True when the server echoed exactly the scope that was requested. */
export function scopeApplied(
  requested: { column: string; id: string },
  echoed: { column: string; id: string } | null | undefined,
): boolean {
  return !!echoed && echoed.column === requested.column && echoed.id === requested.id;
}

const normal = (text: string) => text.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();

/** Joins texts, dropping any that repeat (or are contained in) one already kept. */
export function uniqueSentences(parts: (string | null | undefined)[]): string {
  const kept: string[] = [];
  for (const part of parts) {
    const text = part?.trim();
    if (!text) continue;
    const key = normal(text);
    if (kept.some((k) => normal(k).includes(key) || key.includes(normal(k)))) continue;
    kept.push(text);
  }
  return kept.join(" ");
}

/** Assumptions that only restate the summary are left out. */
export function dedupeAgainst(items: string[], summary: string): string[] {
  const base = normal(summary);
  const seen = new Set<string>();
  return items.filter((item) => {
    const key = normal(item);
    if (!key || base.includes(key) || (base.length > 0 && key.includes(base)) || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export async function querySqlAgentStream(
  datasetId: string,
  question: string,
  onProgress: (message: string, phase: string) => void,
  conversationHistory?: ConversationTurnPayload[],
  options: { scope?: { column: string; id: string }; signal?: AbortSignal; fresh?: boolean } = {},
): Promise<AnalysisResult> {
  const res = await fetch("/api/agent/query/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    signal: options.signal,
    body: JSON.stringify({
      dataset_id: datasetId,
      question,
      conversation_history: conversationHistory ?? [],
      ...(options.scope ? { scope: options.scope } : {}),
      ...(options.fresh ? { fresh: true } : {}),
    }),
  });

  if (!res.ok || !res.body) {
    let detail = `Agent stream failed (${res.status})`;
    try {
      const err = (await res.json()) as { detail?: string };
      if (err.detail) detail = String(err.detail);
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result: AnalysisResult | null = null;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() ?? "";

    for (const chunk of chunks) {
      const dataLine = chunk
        .split("\n")
        .find((line) => line.startsWith("data: "));
      if (!dataLine) continue;

      const event = JSON.parse(dataLine.slice(6)) as {
        type: string;
        message?: string;
        phase?: string;
        payload?: AgentQueryResponse;
      };

      if (event.type === "progress" && event.message) {
        onProgress(event.message, event.phase ?? "info");
      } else if (event.type === "result" && event.payload?.result) {
        if (options.scope && !scopeApplied(options.scope, event.payload.scope)) {
          // An older backend ignores the field and would answer for the whole cohort.
          throw new Error("The backend did not apply the patient filter. Restart it so it picks up the latest code, then ask again.");
        }
        result = mapAgentResultToAnalysis(event.payload.result, question);
      } else if (event.type === "error") {
        throw new Error(event.message ?? "Agent error");
      }
    }
  }

  if (!result) {
    throw new Error("Agent stream ended without a result");
  }
  return result;
}
