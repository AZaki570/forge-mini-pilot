import type { AnalysisResult } from "@/lib/types";

/** Bumped when AnalysisResult changes shape, so an older saved conversation is dropped rather than restored. */
export const THREAD_VERSION = 1;

const isString = (v: unknown): v is string => typeof v === "string";

/** True when a saved conversation entry has what the workspace reads. A bad one must never reach render. */
export function isAnalysisResult(value: unknown): value is AnalysisResult {
  if (!value || typeof value !== "object") return false;
  const m = value as Record<string, unknown>;
  const method = m.methodology as Record<string, unknown> | undefined;
  return (
    isString(m.id) &&
    isString(m.question) &&
    isString(m.headline) &&
    isString(m.interpretation) &&
    isString(m.sql) &&
    isString(m.chartKind) &&
    isString(m.chartXKey) &&
    isString(m.chartYKey) &&
    Array.isArray(m.kpis) &&
    m.kpis.length === 4 &&
    Array.isArray(m.chartData) &&
    Array.isArray(m.tableColumns) &&
    Array.isArray(m.tableRows) &&
    Array.isArray(m.compatibleCharts) &&
    !!method &&
    typeof method === "object" &&
    isString(method.testName)
  );
}

/** The saved conversation if every entry is valid and the version matches; otherwise null. */
export function restoreThread(saved: unknown): AnalysisResult[] | null {
  if (!saved || typeof saved !== "object") return null;
  const record = saved as { v?: unknown; thread?: unknown };
  if (record.v !== THREAD_VERSION || !Array.isArray(record.thread)) return null;
  return record.thread.every(isAnalysisResult) ? record.thread : null;
}
