import type { SandboxRow, SandboxRun } from "./sandbox";
import { deviceStore, tabStore } from "./storagePolicy";

/** Mirrors GET /v1/python/info. The module list lives on the server so the UI cannot drift from it. */
export interface PythonInfo {
  enabled: boolean;
  allowed_modules: string[];
  provided_names: string[];
  limits: {
    timeout_seconds: number;
    max_source_bytes: number;
    max_rows: number;
    max_columns: number;
    stdout_bytes: number;
    max_image_bytes: number;
    max_sql_calls: number;
  };
}

/** Mirrors POST /v1/python/run. */
export interface PythonRun {
  status: "success" | "error";
  stage?: string | null;
  error?: string | null;
  line?: number | null;
  stdout: string;
  stdout_truncated: boolean;
  columns: string[];
  rows: SandboxRow[];
  row_count: number;
  total_rows: number;
  truncated: boolean;
  columns_truncated: boolean;
  image?: string | null;
  /** A checked Plotly figure (traces and layout) the browser draws. */
  figure?: SandboxFigureData | null;
  image_error?: string | null;
  elapsed_ms: number;
}

export interface SandboxFigureData {
  data: Record<string, unknown>[];
  layout: Record<string, unknown>;
}

export type SandboxMode = "sql" | "python";

export function starterPython(): string {
  return [
    "import pandas as pd",
    "",
    "# patients is a copy of the cohort; dictionary describes its columns.",
    "print(patients.shape)",
    "",
    "# Put a DataFrame, Series or single value in `result` to see it as a table.",
    "result = patients.describe()",
    "",
  ].join("\n");
}

/** The result table component takes the SQL run shape, so adapt a Python run to it. */
export function pythonRunToSandboxRun(run: PythonRun): SandboxRun {
  return {
    status: run.status,
    columns: run.columns,
    rows: run.rows,
    row_count: run.row_count,
    truncated: run.truncated,
    elapsed_ms: run.elapsed_ms,
    stage: run.stage,
    error: run.error,
  };
}

export function pythonErrorTitle(run: Pick<PythonRun, "stage" | "line">): string {
  const where = run.line ? ` · line ${run.line}` : "";
  switch (run.stage) {
    case "validation":
      return `Not allowed${where}`;
    case "limit":
      return "Stopped by a limit";
    default:
      return `Python error${where}`;
  }
}

/** One-line status under the toolbar. */
export function pythonSummary(run: PythonRun | null, running: boolean): string {
  if (running) return "Running…";
  if (!run || run.status !== "success") return "";
  const parts: string[] = [];
  if (run.total_rows > 0) {
    const shown = run.row_count.toLocaleString();
    parts.push(
      run.truncated
        ? `first ${shown} of ${run.total_rows.toLocaleString()} rows`
        : `${shown} ${run.row_count === 1 ? "row" : "rows"}`,
    );
  }
  if (run.image || run.figure) parts.push("1 figure");
  parts.push(`${run.elapsed_ms} ms`);
  return parts.join(" · ");
}

/** Message for a failed request (not a Python error). */
export function pythonRequestMessage(status: number | undefined, detail: string): string {
  if (status === 429) return "Another Python run is in progress. Try again in a moment.";
  if (status === 404 && /disabled/i.test(detail)) return "Python mode is turned off on this server.";
  if (status === 404) return "The backend no longer has this dataset (it restarts empty). Re-import the cohort, then run again.";
  return detail;
}

// ---- Per-cohort remembered mode and editor text (sessionStorage, like the SQL editor text) ----
const modeKey = (key: string) => `securequery.sandbox.mode.${key}`;
const textKey = (key: string) => `securequery.sandbox.pytext.${key}`;

export function loadMode(key: string): SandboxMode {
  try {
    return tabStore.get(modeKey(key)) === "python" ? "python" : "sql";
  } catch {
    return "sql";
  }
}

export function saveMode(key: string, mode: SandboxMode): void {
  try {
    tabStore.set(modeKey(key), mode);
  } catch {
    /* storage unavailable: the mode just is not remembered */
  }
}

export function loadPythonText(key: string): string | null {
  try {
    return tabStore.get(textKey(key));
  } catch {
    return null;
  }
}

export function savePythonText(key: string, code: string): void {
  try {
    tabStore.set(textKey(key), code);
  } catch {
    /* storage unavailable */
  }
}
