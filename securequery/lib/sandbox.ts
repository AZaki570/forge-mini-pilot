import { pickRecommendedCharts } from "./chartRecommendations";
import type { AnalysisResult } from "./types";

export type SandboxCell = string | number | boolean | null | unknown[] | Record<string, unknown>;
export type SandboxRow = Record<string, SandboxCell>;

export interface SandboxRun {
  status: "success" | "error";
  columns: string[];
  rows: SandboxRow[];
  row_count: number;
  truncated: boolean;
  elapsed_ms: number;
  stage?: string | null;
  error?: string | null;
}

export interface SchemaColumn {
  name: string;
  type: string;
  description?: string | null;
}

export interface SandboxSchema {
  dataset_id: string;
  table_name: string;
  row_count: number;
  columns: SchemaColumn[];
}

export const SANDBOX_MAX_ROWS = 1000;

export function formatCell(value: SandboxCell): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

const isNum = (v: SandboxCell): v is number => typeof v === "number" && Number.isFinite(v);

/** Columns whose every non-null value is a number. */
function numericColumns(columns: string[], rows: SandboxRow[]): string[] {
  return columns.filter((c) => {
    const vals = rows.map((r) => r[c]).filter((v) => v !== null && v !== undefined);
    return vals.length > 0 && vals.every(isNum);
  });
}

/**
 * Builds a chartable view of a sandbox result, or null when a chart would mislead:
 * truncated, empty, a single scalar, or no numeric column to plot.
 * Axis choice follows the data (first label column, first measure); kinds are ranked
 * by the same shape-based picker the analysis workspace uses.
 */
export function sandboxChartResult(sql: string, run: SandboxRun): AnalysisResult | null {
  if (run.status !== "success" || run.truncated) return null;
  if (run.rows.length < 2 || run.columns.length < 2) return null;

  const numeric = numericColumns(run.columns, run.rows);
  const labels = run.columns.filter((c) => !numeric.includes(c));
  const xKey = labels[0] ?? numeric[0]!;
  const yKey = numeric.find((c) => c !== xKey);
  if (!xKey || !yKey) return null;
  // A series column only helps when it has a handful of groups.
  const seriesCandidate = labels.length >= 2 ? labels[1] : undefined;
  const seriesCount = seriesCandidate
    ? new Set(run.rows.map((r) => formatCell(r[seriesCandidate]!))).size
    : 0;
  const seriesKey = seriesCandidate && seriesCount >= 2 && seriesCount <= 12 && seriesCount * 2 <= run.rows.length ? seriesCandidate : undefined;

  // Raw rows (the same x repeated) would be silently summed or overdrawn by a chart.
  const keys = new Set(run.rows.map((r) => `${formatCell(r[xKey]!)}\u0000${seriesKey ? formatCell(r[seriesKey]!) : ""}`));
  if (keys.size < run.rows.length) return null;

  const chartData = run.rows.map((r) => {
    const out: Record<string, string | number | null> = {};
    for (const c of run.columns) {
      const v = r[c];
      out[c] = v === null || v === undefined ? null : isNum(v) ? v : formatCell(v);
    }
    return out;
  });

  const ranked = pickRecommendedCharts({
    primaryKind: "BAR",
    chartData,
    chartXKey: xKey,
    chartYKey: yKey,
    chartSeriesKey: seriesKey,
  });
  if (ranked.length === 0) return null;

  const cell = { label: "", value: "", sub: "" };
  return {
    id: `sandbox-${run.elapsed_ms}-${run.row_count}`,
    question: "",
    headline: "",
    interpretation: "",
    kpis: [cell, cell, cell, cell],
    chartKind: ranked[0]!,
    compatibleCharts: ranked,
    chartData,
    chartXKey: xKey,
    chartYKey: yKey,
    chartSeriesKey: seriesKey,
    chartXLabel: xKey,
    chartYLabel: yKey,
    chartDescription: `${yKey} by ${xKey}${seriesKey ? `, split by ${seriesKey}` : ""}`,
    tableColumns: run.columns,
    tableRows: [],
    sql,
    methodology: { testName: "", testStatistic: "", degreesOfFreedom: "", variableRoles: "" },
  };
}

/** RFC 4180 CSV. Text cells that spreadsheets would run as formulas get a leading apostrophe. */
export function rowsToCsv(columns: string[], rows: SandboxRow[]): string {
  const esc = (v: SandboxCell): string => {
    let s = formatCell(v);
    if (typeof v === "string" && /^[=+\-@\t\r]/.test(s)) s = `'${s}`;
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns.map(esc).join(","), ...rows.map((r) => columns.map((c) => esc(r[c] ?? null)).join(","))].join(
    "\r\n",
  );
}

// ---- Run history (browser-local; SQL and counts only, never result rows or error text) ----

export interface HistoryEntry {
  id: string;
  sql: string;
  ranAt: string;
  status: "success" | "error";
  rowCount: number;
  elapsedMs: number;
}

export const HISTORY_LIMIT = 50;
const historyKey = (datasetId: string) => `securequery.sandbox.history.${datasetId}`;

export function pushHistory(history: HistoryEntry[], entry: HistoryEntry): HistoryEntry[] {
  const rest = history.filter((h) => h.sql.trim() !== entry.sql.trim());
  return [entry, ...rest].slice(0, HISTORY_LIMIT);
}

export function loadHistory(datasetId: string): HistoryEntry[] {
  try {
    const raw = window.localStorage.getItem(historyKey(datasetId));
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((h): h is HistoryEntry => !!h && typeof h.sql === "string" && typeof h.id === "string")
      .slice(0, HISTORY_LIMIT);
  } catch {
    return [];
  }
}

export function saveHistory(datasetId: string, history: HistoryEntry[]): void {
  try {
    window.localStorage.setItem(historyKey(datasetId), JSON.stringify(history.slice(0, HISTORY_LIMIT)));
  } catch {
    /* storage unavailable: history is a convenience only */
  }
}

export function clearHistory(datasetId: string): void {
  try {
    window.localStorage.removeItem(historyKey(datasetId));
  } catch {
    /* ignore */
  }
}

// ---- Handoff from the analysis workspace ----

const DRAFT_KEY = "securequery.sandbox.draft";

/** Stashes SQL for the sandbox page to pick up (sessionStorage so it never outlives the tab). */
export function stashSandboxDraft(sql: string): void {
  try {
    window.sessionStorage.setItem(DRAFT_KEY, sql);
  } catch {
    /* ignore */
  }
}

export function takeSandboxDraft(): string | null {
  try {
    const sql = window.sessionStorage.getItem(DRAFT_KEY);
    if (sql !== null) window.sessionStorage.removeItem(DRAFT_KEY);
    return sql;
  } catch {
    return null;
  }
}

/** Default query for an empty editor: a quick look at the first rows. */
export function starterSql(tableName: string): string {
  return `SELECT *\nFROM ${tableName}\nLIMIT 100`;
}

/** The agent labels its queries with comment headers and may return two; the sandbox takes the first. */
export function primarySqlFromResult(sql: string): string {
  const first = sql.split(/^-- Chart data query\s*$/m)[0] ?? sql;
  return first.replace(/^-- Answer query\s*\n/, "").trim();
}

// ---- Editor text survives leaving the page (sessionStorage, per cohort ID) ----

const textKey = (key: string) => `securequery.sandbox.text.${key}`;

export function loadEditorText(key: string): string | null {
  try {
    return window.sessionStorage.getItem(textKey(key));
  } catch {
    return null;
  }
}

export function saveEditorText(key: string, sql: string): void {
  try {
    window.sessionStorage.setItem(textKey(key), sql);
  } catch {
    /* ignore */
  }
}

/** Whether a result's SQL is a real query worth opening in the sandbox. */
export function hasRealSql(sql: string): boolean {
  const body = primarySqlFromResult(sql);
  return body.length > 0 && !/^--\s*no sql returned/i.test(body);
}
