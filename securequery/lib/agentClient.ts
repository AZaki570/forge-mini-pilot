import type { AnalysisResult, ChartKind, CrossCheckResult, PrepIssue } from "./types";

/** JSON shape returned by FastAPI `SQLAgentOutput`. */
export interface FinalResultPayload {
  status: "success" | "error" | "clarification_required";
  question: string;
  task_type?: "sql_only" | "visualization_only" | "both" | null;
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
  presentation?: {
    type: string;
    x_axis?: string | null;
    y_axis?: string | null;
    color_series?: string | null;
    x_label?: string | null;
    y_label?: string | null;
    color_label?: string | null;
    title?: string | null;
    description?: string | null;
  } | null;
  metadata?: {
    sql?: string | null;
    visualization_sql?: string | null;
    tables_used?: string[];
    assumptions?: string[];
    verified?: boolean;
    cross_check?: CrossCheckResult | null;
    answer_id?: string | null;
  } | null;
  error?: string | null;
  clarification_question?: string | null;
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
}

function presentationToChart(presentation?: FinalResultPayload["presentation"]): ChartKind {
  const t = presentation?.type;
  if (t === "line") return "LINE";
  if (t === "pie") return "PIE";
  if (t === "scatter") return "SCATTER";
  if (t === "bar") return "BAR";
  return "BAR";
}

export function mapAgentResultToAnalysis(
  payload: FinalResultPayload,
  question: string,
): AnalysisResult {
  const id = `agent-${Date.now()}`;
  const data = payload.data;
  const presentation = payload.presentation;
  const answer = payload.answer;
  const meta = payload.metadata;
  const crossCheck = meta?.cross_check ?? null;
  // A disagreed answer must never show a number, table or chart, even if one was sent.
  const disagreed = crossCheck?.status === "disagreed";

  const chartData = (disagreed ? [] : data?.rows ?? []).map((row) => {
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

  const tableColumns =
    data?.columns.map((c) => c.key) ??
    (answer?.value !== undefined && answer.value !== null ? ["Answer"] : []);
  const tableRows: Record<string, string | number>[] = chartData.map((row) => {
    const out: Record<string, string | number> = {};
    for (const [key, value] of Object.entries(row)) out[key] = value ?? "";
    return out;
  });
  if (!disagreed && tableRows.length === 0 && answer?.value !== undefined && answer.value !== null) {
    tableRows.push({ Answer: String(answer.display_value ?? answer.value) });
  }

  const xKey = presentation?.x_axis ?? tableColumns[0] ?? "x";
  const yKey =
    presentation?.y_axis ??
    tableColumns.find((c) => c !== xKey) ??
    tableColumns[0] ??
    "y";

  const headline =
    payload.status === "error"
      ? payload.error ?? "Query failed"
      : payload.status === "clarification_required"
        ? payload.clarification_question ?? "Clarification required"
        : presentation?.title ?? answer?.title ?? "Query result";

  const interpretation = disagreed
    ? (crossCheck?.reason ?? "Two independent checks did not agree.")
    : payload.status === "error"
      ? (payload.error ?? "The SQL agent returned an error.")
      : payload.status === "clarification_required"
        ? (payload.clarification_question ?? "")
        : [
            answer?.summary,
            presentation?.description,
            meta?.assumptions?.length
              ? `Assumptions: ${meta.assumptions.join("; ")}`
              : null,
            meta?.verified ? "SQL verified and executed on server dataset." : null,
          ]
            .filter(Boolean)
            .join(" ");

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

  const requestedChart = presentationToChart(presentation ?? undefined);
  const chartKind =
    requestedChart === "PIE" && presentation?.color_series
      ? "BAR"
      : requestedChart;
  const isChartPresentation = ["bar", "line", "pie", "scatter"].includes(
    presentation?.type ?? "",
  );
  const hasChart =
    payload.status === "success" && isChartPresentation && chartData.length > 0;
  const taskType = payload.task_type ?? (isChartPresentation ? "visualization_only" : "sql_only");

  return {
    id,
    question,
    headline,
    interpretation,
    kpis,
    chartKind,
    compatibleCharts: hasChart
      ? presentation?.color_series
        ? ["BAR", "LINE", "SCATTER"]
        : ["BAR", "LINE", "PIE", "SCATTER"]
      : [],
    chartXKey: xKey,
    chartYKey: yKey,
    chartSeriesKey: presentation?.color_series ?? undefined,
    chartXLabel: presentation?.x_label ?? undefined,
    chartYLabel: presentation?.y_label ?? undefined,
    chartTitle: presentation?.title ?? undefined,
    chartDescription: presentation?.description ?? undefined,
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
): Promise<AnalysisResult> {
  return querySqlAgentStream(datasetId, question, () => {});
}

export async function querySqlAgentStream(
  datasetId: string,
  question: string,
  onProgress: (message: string, phase: string) => void,
): Promise<AnalysisResult> {
  const res = await fetch("/api/agent/query/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ dataset_id: datasetId, question }),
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
