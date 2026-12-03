"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Download, History, Play, Wand2 } from "lucide-react";
import { useDataset } from "@/context/DatasetProvider";
import { getGrain } from "@/lib/patientLevel";
import { AnalysisChart } from "@/components/AnalysisChart";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import { ThemePicker } from "@/components/CodeBlock";
import { quoteIdentifier, SqlEditor, type SqlEditorHandle } from "@/components/SqlEditor";
import { CHART_LABELS } from "@/lib/chartLabels";
import { downloadTextFile } from "@/lib/csv";
import {
  clearHistory,
  formatCell,
  loadEditorText,
  loadHistory,
  pushHistory,
  rowsToCsv,
  sandboxChartResult,
  saveEditorText,
  saveHistory,
  SANDBOX_MAX_ROWS,
  starterSql,
  takeSandboxDraft,
  type HistoryEntry,
  type SandboxRun,
  type SandboxSchema,
} from "@/lib/sandbox";
import { fetchPythonInfo, fetchSandboxSchema, runSandboxPython, runSandboxSql } from "@/lib/sandboxClient";
import {
  loadMode,
  loadPythonText,
  pythonErrorTitle,
  pythonRequestMessage,
  pythonRunToSandboxRun,
  pythonSummary,
  saveMode,
  savePythonText,
  starterPython,
  type PythonInfo,
  type PythonRun,
  type SandboxMode,
} from "@/lib/pythonSandbox";
import { safeFormatSql } from "@/lib/sqlFormat";
import type { ChartKind } from "@/lib/types";

const SandboxFigure = dynamic(() => import("@/components/SandboxFigure"), {
  ssr: false,
  loading: () => <div className="p-6 text-[13px] text-[#6b6875]">Loading figure…</div>,
});

type ResultTab = "table" | "chart";

function timeLabel(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

export function SandboxView() {
  const { activeDataset } = useDataset();
  if (!activeDataset) {
    return (
      <NoDatasetPlaceholder
        title="Import a cohort to open the SQL sandbox"
        description="Write and run your own read-only SQL against the imported dataset."
      />
    );
  }
  // Scope local SQL and history to this cohort ID so same-named files cannot share queries.
  return (
    <Sandbox
      key={activeDataset.id}
      datasetId={activeDataset.id}
      datasetName={activeDataset.name}
      storageKey={activeDataset.id}
      rowsAreDays={getGrain(activeDataset).repeated}
      patientCount={getGrain(activeDataset).entities}
    />
  );
}

/**
 * Editor text and history are scoped to the cohort ID. Remembered datasets keep
 * that ID; a newly imported cohort starts with its own local SQL state.
 */
function Sandbox({
  datasetId,
  datasetName,
  storageKey,
  rowsAreDays,
  patientCount,
}: {
  datasetId: string;
  datasetName: string;
  storageKey: string;
  /** Each row is one ICU day for one patient, so a row is not a patient. */
  rowsAreDays: boolean;
  patientCount: number | null;
}) {
  const editor = useRef<SqlEditorHandle>(null);
  const [sqlText, setSqlText] = useState("");
  const [schema, setSchema] = useState<SandboxSchema | null>(null);
  const [schemaError, setSchemaError] = useState<string | null>(null);
  const [run, setRun] = useState<SandboxRun | null>(null);
  const [ranSql, setRanSql] = useState("");
  const [requestError, setRequestError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [history, setHistory] = useState<HistoryEntry[]>(() => loadHistory(storageKey));
  const [railView, setRailView] = useState<"schema" | "history">("schema");
  const [tab, setTab] = useState<ResultTab>("table");
  const [chartKind, setChartKind] = useState<ChartKind | null>(null);
  const [filter, setFilter] = useState("");
  const [note, setNote] = useState<string | null>(null);
  const [mode, setMode] = useState<SandboxMode>(() => loadMode(storageKey));
  const [pyText, setPyText] = useState(() => loadPythonText(storageKey) || starterPython());
  const [pyInfo, setPyInfo] = useState<PythonInfo | null>(null);
  const [pyRun, setPyRun] = useState<PythonRun | null>(null);
  const abort = useRef<AbortController | null>(null);
  const draft = useRef<string | null | undefined>(undefined);
  const sqlRef = useRef(sqlText);
  const pyRef = useRef(pyText);
  // Python mode only exists when the server says it is on; otherwise the page behaves as before.
  const pythonOn = pyInfo?.enabled === true;
  const activeMode: SandboxMode = pythonOn ? mode : "sql";
  useEffect(() => {
    pyRef.current = pyText;
    savePythonText(storageKey, pyText);
  }, [pyText, storageKey]);
  useEffect(() => {
    saveMode(storageKey, mode);
  }, [mode, storageKey]);
  useEffect(() => {
    const controller = new AbortController();
    fetchPythonInfo(controller.signal).then((info) => {
      if (!controller.signal.aborted) setPyInfo(info);
    });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    sqlRef.current = sqlText;
    if (sqlText) saveEditorText(storageKey, sqlText);
  }, [sqlText, storageKey]);

  // Schema + history + starting text (handoff draft wins over the starter query).
  useEffect(() => {
    if (draft.current === undefined) draft.current = takeSandboxDraft();
    const controller = new AbortController();
    fetchSandboxSchema(datasetId, controller.signal)
      .then((s) => {
        setSchema(s);
        setSchemaError(null);
        setSqlText((cur) => cur || draft.current || loadEditorText(storageKey) || starterSql(s.table_name));
      })
      .catch((err: Error) => {
        if (controller.signal.aborted) return;
        setSchemaError(err.message);
        setSqlText((cur) => cur || draft.current || loadEditorText(storageKey) || starterSql("patients"));
      });
    return () => controller.abort();
  }, [datasetId, storageKey]);

  const execute = useCallback(async (override?: string) => {
    const text = override ?? sqlRef.current;
    sqlRef.current = text;
    if (!text.trim()) return;
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    setRunning(true);
    setRequestError(null);
    setNote(null);
    try {
      const result = await runSandboxSql(datasetId, text, controller.signal);
      if (controller.signal.aborted) return;
      setRun(result);
      setRanSql(text);
      setChartKind(null);
      // History keeps SQL and counts only: never rows, and never error text (it can quote a value).
      setHistory((prev) => {
        const next = pushHistory(prev, {
          id: `${Date.now()}`,
          sql: text,
          ranAt: new Date().toISOString(),
          status: result.status,
          rowCount: result.row_count,
          elapsedMs: result.elapsed_ms,
        });
        saveHistory(storageKey, next);
        return next;
      });
    } catch (err) {
      if (controller.signal.aborted) return;
      const status = (err as { status?: number }).status;
      setRun(null);
      setRequestError(
        status === 404
          ? "The backend no longer has this dataset (it restarts empty). Re-import the cohort, then run again."
          : err instanceof Error
            ? err.message
            : "Could not reach the SQL service.",
      );
    } finally {
      if (abort.current === controller) setRunning(false);
    }
  }, [datasetId, storageKey]);

  const executePython = useCallback(async (override?: string) => {
    const code = override ?? pyRef.current;
    pyRef.current = code;
    if (!code.trim()) return;
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    setRunning(true);
    setRequestError(null);
    setNote(null);
    try {
      const result = await runSandboxPython(datasetId, code, controller.signal);
      if (controller.signal.aborted) return;
      setPyRun(result);
    } catch (err) {
      if (controller.signal.aborted) return;
      setPyRun(null);
      setRequestError(
        pythonRequestMessage(
          (err as { status?: number }).status,
          err instanceof Error ? err.message : "Could not reach the Python service.",
        ),
      );
    } finally {
      if (abort.current === controller) setRunning(false);
    }
  }, [datasetId]);

  const switchMode = (next: SandboxMode) => {
    if (next === mode) return;
    abort.current?.abort();
    setRunning(false);
    setRequestError(null);
    setNote(null);
    setMode(next);
  };

  useEffect(() => () => abort.current?.abort(), []);

  const format = useCallback((override?: string) => {
    const formatted = safeFormatSql(override ?? sqlRef.current);
    if (formatted === null) {
      setNote("Could not format this query without changing it, so it was left as is.");
      return;
    }
    setNote(null);
    setSqlText(formatted);
  }, []);

  const chart = useMemo(() => (run ? sandboxChartResult(ranSql, run) : null), [run, ranSql]);
  const activeKind: ChartKind | null = chart
    ? chartKind && chart.compatibleCharts.includes(chartKind)
      ? chartKind
      : chart.chartKind
    : null;

  const visibleColumns = useMemo(() => {
    const q = filter.trim().toLowerCase();
    const cols = schema?.columns ?? [];
    return q ? cols.filter((c) => c.name.toLowerCase().includes(q)) : cols;
  }, [schema, filter]);

  const exportCsv = () => {
    if (!run || run.status !== "success") return;
    const stamp = new Date().toISOString().slice(0, 10);
    downloadTextFile(`sandbox-${datasetName.replace(/[^\w.-]+/g, "_")}-${stamp}.csv`, rowsToCsv(run.columns, run.rows));
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#f7f6fa] lg:flex-row">
      {/* Left rail: schema and history */}
      <aside
        aria-label="Schema and history"
        className="order-2 flex max-h-[35%] min-h-0 shrink-0 flex-col overflow-hidden border-t border-[#e6e4eb] bg-white lg:order-1 lg:max-h-none lg:w-72 lg:border-t-0 lg:border-r"
      >
        <div role="group" aria-label="Sandbox rail view" className="grid shrink-0 grid-cols-2 border-b border-[#e6e4eb] bg-[#f7f6fa] p-1">
          <button
            type="button"
            aria-pressed={railView === "schema"}
            onClick={() => setRailView("schema")}
            className={`flex min-h-9 items-center justify-center gap-2 rounded-md px-3 py-1.5 text-[13px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84] ${railView === "schema" ? "bg-white text-[#4e2a84] ring-1 ring-[#e6e4eb]" : "text-[#55525e] hover:bg-white/70"}`}
          >
            Schema
          </button>
          <button
            type="button"
            aria-pressed={railView === "history"}
            onClick={() => setRailView("history")}
            className={`flex min-h-9 items-center justify-center gap-2 rounded-md px-3 py-1.5 text-[13px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84] ${railView === "history" ? "bg-white text-[#4e2a84] ring-1 ring-[#e6e4eb]" : "text-[#55525e] hover:bg-white/70"}`}
          >
            <History className="h-3.5 w-3.5" aria-hidden />
            History
            <span className="rounded-full bg-[#f1ecf8] px-1.5 py-0.5 text-[12px] tabular-nums text-[#4e2a84]">
              {history.length}
            </span>
          </button>
        </div>

        {railView === "schema" ? (
        <section id="sandbox-schema-panel" aria-label="Schema" className="flex min-h-0 flex-1 flex-col">
          <div className="border-b border-[#eeebf3] px-4 py-3">
            <h2 className="text-[13px] font-semibold text-[#1c1a22]">Table</h2>
            <button
              type="button"
              onClick={() => schema && editor.current?.insert(schema.table_name)}
              disabled={!schema}
              className="mt-1 font-mono text-[13px] font-semibold text-[#4e2a84] hover:underline disabled:no-underline"
              translate="no"
            >
              {schema?.table_name ?? "patients"}
            </button>
            {schema && (
              <span className="ml-2 text-[12px] tabular-nums text-[#6b6875]">
                {schema.row_count.toLocaleString()} {rowsAreDays ? "ICU days (rows)" : "rows"} · {schema.columns.length} columns
              </span>
            )}
            {rowsAreDays && (
              <p className="mt-2 rounded-md bg-[#f1ecf8] px-2.5 py-1.5 text-[12px] leading-snug text-[#3d2a63]">
                Each row is one day in the ICU for one patient, not one patient
                {patientCount ? ` (${patientCount.toLocaleString()} patients)` : ""}. Count patients with{" "}
                <code className="font-mono font-semibold" translate="no">COUNT(DISTINCT patient_id)</code>; count rows only to count ICU days. Patient-level columns such as age repeat on every day, so average them over one row per patient.
              </p>
            )}
            <label className="mt-2 block">
              <span className="sr-only">Filter columns</span>
              <input
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Filter columns"
                autoComplete="off"
                className="h-8 w-full rounded-md border border-[#d4d0dd] bg-white px-2 text-[13px] text-[#1c1a22] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84]"
              />
            </label>
          </div>
          {schemaError ? (
            <p role="alert" className="px-4 py-3 text-[13px] leading-snug text-[#9a2a2a]">
              Schema unavailable: {schemaError}
            </p>
          ) : !schema ? (
            <p className="px-4 py-3 text-[13px] text-[#6b6875]">Loading columns…</p>
          ) : (
            <ul className="min-h-0 flex-1 overflow-y-auto py-1" translate="no">
              {visibleColumns.map((c) => (
                <li key={c.name}>
                  <button
                    type="button"
                    onClick={() => editor.current?.insert(quoteIdentifier(c.name))}
                    title={c.description ?? undefined}
                    className="flex w-full items-baseline justify-between gap-2 px-4 py-1.5 text-left hover:bg-[#f3effa] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[#4e2a84]"
                  >
                    <span className="truncate font-mono text-[12.5px] text-[#1c1a22]">{c.name}</span>
                    <span className="shrink-0 font-mono text-[11.5px] lowercase text-[#6b6875]">{c.type}</span>
                  </button>
                </li>
              ))}
              {visibleColumns.length === 0 && (
                <li className="px-4 py-2 text-[13px] text-[#6b6875]">No column matches “{filter}”.</li>
              )}
            </ul>
          )}
        </section>
        ) : (
        <section id="sandbox-history-panel" aria-label="Query history" className="flex min-h-0 flex-1 flex-col">
          <div className="flex items-center justify-between gap-3 border-b border-[#eeebf3] px-4 py-3">
            <h2 className="flex items-center gap-1.5 text-[13px] font-semibold text-[#1c1a22]">
              Recent queries
            </h2>
            <button
              type="button"
              onClick={() => {
                clearHistory(storageKey);
                setHistory([]);
              }}
              disabled={history.length === 0}
              className="rounded-md px-2 py-1 text-[12px] font-medium text-[#4e2a84] hover:bg-[#f1ecf8] disabled:cursor-not-allowed disabled:text-[#6b6875] disabled:hover:bg-transparent focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84]"
            >
              Clear
            </button>
          </div>
          {history.length === 0 ? (
            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
              <p className="text-[14px] font-medium text-[#1c1a22]">No saved queries yet</p>
              <p className="mt-1 text-[13px] leading-relaxed text-[#6b6875]">
                Run a query to add it here. Select a saved query to load its SQL into the editor; it will not run until you press Run.
              </p>
              <p className="mt-3 border-t border-[#eeebf3] pt-3 text-[12px] leading-relaxed text-[#6b6875]">
                History stays on this device for this cohort and stores SQL and run counts only. Result rows are never saved here.
              </p>
            </div>
          ) : (
            <ul className="min-h-0 flex-1 overflow-y-auto py-1">
              {history.map((h) => (
                <li key={h.id}>
                  <button
                    type="button"
                    onClick={() => {
                      setMode("sql");
                      setSqlText(h.sql);
                      editor.current?.focus();
                    }}
                    aria-label={`Load query from ${timeLabel(h.ranAt)}: ${h.status === "success" ? "success" : "failure"}, ${h.rowCount.toLocaleString()} ${h.rowCount === 1 ? "row" : "rows"}, ${h.elapsedMs} milliseconds. Does not run the query.`}
                    className="block w-full border-b border-[#f0eef4] px-4 py-3 text-left hover:bg-[#f3effa] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[#4e2a84]"
                  >
                    <span className="block truncate font-mono text-[12px] leading-relaxed text-[#1c1a22]" translate="no">
                      {h.sql.replace(/\s+/g, " ")}
                    </span>
                    <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] text-[#55525e]">
                      <span className={`font-semibold ${h.status === "success" ? "text-[#15803d]" : "text-[#b91c1c]"}`}>
                        {h.status === "success" ? "Success" : "Failure"}
                      </span>
                      <span>{h.rowCount.toLocaleString()} {h.rowCount === 1 ? "row" : "rows"} · {h.elapsedMs} ms</span>
                      <time dateTime={h.ranAt} className="text-[#6b6875]">{timeLabel(h.ranAt)}</time>
                    </span>
                    <span className="sr-only">Select to load SQL into the editor. It will not run automatically.</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
        )}
      </aside>

      {/* Main: editor + results */}
      <div className="order-1 flex min-h-0 min-w-0 flex-1 flex-col lg:order-2">
        <div className="flex flex-wrap items-center gap-2 border-b border-[#e6e4eb] bg-white px-4 py-2.5">
          {pythonOn && (
            <div role="group" aria-label="Sandbox language" className="mr-1 flex gap-1 rounded-lg bg-[#f7f6fa] p-1">
              {(["sql", "python"] as const).map((id) => (
                <button
                  key={id}
                  type="button"
                  aria-pressed={activeMode === id}
                  onClick={() => switchMode(id)}
                  className={`min-h-8 rounded-md px-3 py-1 text-[13px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84] ${
                    activeMode === id ? "bg-white text-[#4e2a84] ring-1 ring-[#e6e4eb]" : "text-[#55525e] hover:bg-white/70"
                  }`}
                >
                  {id === "sql" ? "SQL" : "Python"}
                </button>
              ))}
            </div>
          )}
          <button
            type="button"
            onClick={() => (activeMode === "python" ? executePython() : execute())}
            disabled={running || !(activeMode === "python" ? pyText : sqlText).trim()}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#4e2a84] px-4 text-[14px] font-semibold text-white hover:bg-[#3b1f66] disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
          >
            <Play className="h-3.5 w-3.5" aria-hidden />
            {running ? "Running…" : "Run"}
          </button>
          {activeMode === "sql" && (
            <button
              type="button"
              onClick={() => format()}
              disabled={!sqlText.trim()}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[#d4d0dd] bg-white px-3 text-[14px] font-medium text-[#3d3a45] hover:border-[#4e2a84] disabled:opacity-60"
            >
              <Wand2 className="h-3.5 w-3.5" aria-hidden />
              Format
            </button>
          )}
          <div className="ml-auto"><ThemePicker /></div>
          <span className="hidden text-[12px] text-[#6b6875] sm:inline">
            <kbd className="rounded border border-[#d4d0dd] bg-white px-1 font-sans">⌘/Ctrl</kbd>{" "}
            <kbd className="rounded border border-[#d4d0dd] bg-white px-1 font-sans">Enter</kbd> to run ·{" "}
            {activeMode === "python" ? "allow-listed modules only" : "read-only, one statement"}
          </span>
        </div>

        {activeMode === "python" && pyInfo && <PythonHelp info={pyInfo} rowsAreDays={rowsAreDays} />}

        <div className="h-56 shrink-0 border-b border-[#e6e4eb] lg:h-64">
          <SqlEditor
            key={activeMode}
            ref={editor}
            language={activeMode}
            value={activeMode === "python" ? pyText : sqlText}
            onChange={activeMode === "python" ? setPyText : setSqlText}
            onRun={activeMode === "python" ? executePython : execute}
            onFormat={format}
            schema={activeMode === "python" ? null : schema}
          />
        </div>

        {activeMode === "python" ? (
          <PythonResults run={pyRun} running={running} requestError={requestError} />
        ) : (

        <div className="flex min-h-0 flex-1 flex-col bg-white">
          <div className="flex flex-wrap items-center gap-3 border-b border-[#eeebf3] px-4 py-2">
            <div role="group" aria-label="Result view" className="flex gap-1">
              {(["table", "chart"] as const).map((id) => (
                <button
                  key={id}
                  type="button"
                  aria-pressed={tab === id}
                  onClick={() => setTab(id)}
                  className={`rounded-md px-3 py-1.5 text-[13px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84] ${
                    tab === id ? "bg-[#f3effa] text-[#4e2a84]" : "text-[#55525e] hover:bg-[#f7f6fa]"
                  }`}
                >
                  {id === "table" ? "Table" : "Chart"}
                </button>
              ))}
            </div>
            <p aria-live="polite" className="text-[13px] tabular-nums text-[#55525e]">
              {running
                ? "Running…"
                : run?.status === "success"
                  ? `${run.row_count.toLocaleString()} ${run.row_count === 1 ? "row" : "rows"}${
                      run.truncated ? ` (first ${SANDBOX_MAX_ROWS.toLocaleString()})` : ""
                    } · ${run.elapsed_ms} ms`
                  : ""}
            </p>
            {run?.status === "success" && run.rows.length > 0 && (
              <button
                type="button"
                onClick={exportCsv}
                className="ml-auto inline-flex items-center gap-1.5 rounded-md border border-[#d4d0dd] px-2.5 py-1.5 text-[13px] font-medium text-[#3d3a45] hover:border-[#4e2a84]"
              >
                <Download className="h-3.5 w-3.5" aria-hidden />
                {run.truncated ? `Export first ${SANDBOX_MAX_ROWS.toLocaleString()} rows` : "Export CSV"}
              </button>
            )}
          </div>

          {note && (
            <p role="status" className="border-b border-[#eeebf3] bg-[#fff8e6] px-4 py-2 text-[13px] text-[#6b4a00]">
              {note}
            </p>
          )}

          <div className="min-h-0 flex-1 overflow-auto">
            {requestError ? (
              <p role="alert" className="m-4 rounded-lg border border-[#f0c4c4] bg-[#fdf1f1] px-4 py-3 text-[14px] text-[#7a1f1f]">
                {requestError}
              </p>
            ) : run?.status === "error" ? (
              <div role="alert" className="m-4 rounded-lg border border-[#f0c4c4] bg-[#fdf1f1] px-4 py-3">
                <p className="text-[12px] font-semibold uppercase tracking-wide text-[#9a2a2a]">
                  {run.stage === "execution" ? "Query failed" : `Rejected · ${run.stage ?? "validation"}`}
                </p>
                <p className="mt-1 whitespace-pre-wrap font-mono text-[13px] leading-relaxed text-[#7a1f1f]" translate="no">
                  {run.error}
                </p>
              </div>
            ) : !run ? (
              <p className="px-4 py-6 text-[14px] text-[#6b6875]">
                Run a query to see rows here. Edits never change the dataset.
              </p>
            ) : tab === "table" ? (
              <ResultTable run={run} />
            ) : chart && activeKind ? (
              <div className="flex h-full min-h-[320px] flex-col gap-3 p-4">
                <div className="flex flex-wrap gap-1" role="group" aria-label="Chart type">
                  {chart.compatibleCharts.map((k) => (
                    <button
                      key={k}
                      type="button"
                      aria-pressed={activeKind === k}
                      onClick={() => setChartKind(k)}
                      className={`rounded-md border px-2.5 py-1 text-[12px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
                        activeKind === k
                          ? "border-[#4e2a84] bg-[#4e2a84] text-white"
                          : "border-[#e6e4eb] text-[#3d3a45] hover:border-[#c9b8e6]"
                      }`}
                    >
                      {CHART_LABELS[k]}
                    </button>
                  ))}
                </div>
                <div className="min-h-[280px] flex-1">
                  <AnalysisChart result={chart} chartKind={activeKind} engine="echarts" />
                </div>
              </div>
            ) : (
              <p className="px-4 py-6 text-[14px] leading-relaxed text-[#55525e]">
                {run.truncated
                  ? `This result is capped at ${SANDBOX_MAX_ROWS.toLocaleString()} rows, so a chart would show a partial picture. Add a filter or aggregate to chart it.`
                  : "A chart needs at least two rows, a label column and a numeric column. Try grouping with GROUP BY."}
              </p>
            )}
          </div>
        </div>
        )}
      </div>
    </div>
  );
}

function PythonHelp({ info, rowsAreDays }: { info: PythonInfo; rowsAreDays: boolean }) {
  const names: Record<string, string> = {
    patients: rowsAreDays
      ? "the cohort as a pandas DataFrame, one row per patient per ICU day (your own copy); count patients with patients.patient_id.nunique()"
      : "the cohort as a pandas DataFrame (your own copy)",
    dictionary: "the data dictionary DataFrame",
    sql: 'run read-only SQL, e.g. sql("SELECT ... FROM patients"), and get a DataFrame',
    result: "assign a DataFrame, Series or value to show it as a table",
    fig: "a Plotly figure, drawn in the page (Matplotlib and seaborn plots show automatically as images)",
  };
  return (
    <section
      aria-label="What you can use in Python mode"
      className="max-h-40 shrink-0 overflow-y-auto border-b border-[#e6e4eb] bg-[#f7f6fa] px-4 py-2 text-[12px] leading-relaxed text-[#3d3a45]"
    >
      <p>
        <span className="font-semibold text-[#1c1a22]">You have:</span>{" "}
        {info.provided_names.map((n, i) => (
          <span key={n}>
            {i > 0 && "; "}
            <code className="font-mono font-semibold text-[#1c1a22]" translate="no">{n}</code>
            {names[n] ? ` — ${names[n]}` : ""}
          </span>
        ))}
        .
      </p>
      <p className="mt-1">
        <span className="font-semibold text-[#1c1a22]">Modules:</span>{" "}
        <span className="font-mono" translate="no">{info.allowed_modules.join(", ")}</span>. Files, network, processes and
        everything else are blocked. Limits: {info.limits.timeout_seconds} s, {info.limits.max_rows.toLocaleString()} result rows.
      </p>
    </section>
  );
}

function PythonResults({
  run,
  running,
  requestError,
}: {
  run: PythonRun | null;
  running: boolean;
  requestError: string | null;
}) {
  const summary = pythonSummary(run, running);
  return (
    <div className="flex min-h-0 flex-1 flex-col bg-white">
      <div className="flex flex-wrap items-center gap-3 border-b border-[#eeebf3] px-4 py-2">
        <h2 className="text-[13px] font-semibold text-[#1c1a22]">Output</h2>
        <p aria-live="polite" className="text-[13px] tabular-nums text-[#55525e]">{summary}</p>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {requestError ? (
          <p role="alert" className="m-4 rounded-lg border border-[#f0c4c4] bg-[#fdf1f1] px-4 py-3 text-[14px] text-[#7a1f1f]">
            {requestError}
          </p>
        ) : !run ? (
          <p className="px-4 py-6 text-[14px] text-[#6b6875]">
            Run your code to see printed output, a result table and figures here. Edits never change the dataset.
          </p>
        ) : (
          <>
            {run.status === "error" && (
              <div role="alert" className="m-4 rounded-lg border border-[#f0c4c4] bg-[#fdf1f1] px-4 py-3">
                <p className="text-[12px] font-semibold uppercase tracking-wide text-[#9a2a2a]">{pythonErrorTitle(run)}</p>
                <p className="mt-1 whitespace-pre-wrap font-mono text-[13px] leading-relaxed text-[#7a1f1f]" translate="no">
                  {run.error}
                </p>
              </div>
            )}
            {run.stdout && (
              <section aria-label="Printed output" className="border-b border-[#eeebf3] px-4 py-3">
                <h3 className="text-[12px] font-semibold text-[#55525e]">Printed</h3>
                <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap font-mono text-[13px] leading-relaxed text-[#1c1a22]" translate="no">
                  {run.stdout}
                </pre>
                {run.stdout_truncated && <p className="mt-1 text-[12px] text-[#6b4a00]">Output was cut off at the size limit.</p>}
              </section>
            )}
            {run.status === "success" && run.columns.length > 0 && (
              <section aria-label="Result table" className="border-b border-[#eeebf3]">
                <h3 className="px-4 pt-3 text-[12px] font-semibold text-[#55525e]">
                  result{run.truncated ? ` (first ${run.row_count.toLocaleString()} of ${run.total_rows.toLocaleString()} rows)` : ""}
                  {run.columns_truncated ? " (columns cut off)" : ""}
                </h3>
                <ResultTable run={pythonRunToSandboxRun(run)} />
              </section>
            )}
            {run.image && (
              <section aria-label="Figure" className="px-4 py-3">
                <h3 className="text-[12px] font-semibold text-[#55525e]">Figure</h3>
                {/* eslint-disable-next-line @next/next/no-img-element -- a data URL from the server, not an optimizable asset */}
                <img src={run.image} alt="Figure produced by your code" className="mt-2 h-auto max-w-full border border-[#e6e4eb]" />
              </section>
            )}
            {run.figure && (
              <section aria-label="Figure" className="px-4 py-3">
                <h3 className="text-[12px] font-semibold text-[#55525e]">Figure</h3>
                <div className="mt-2 border border-[#e6e4eb]">
                  <SandboxFigure figure={run.figure} />
                </div>
              </section>
            )}
            {run.image_error && (
              <p role="status" className="mx-4 my-3 rounded-lg border border-[#e8d9a8] bg-[#fff8e6] px-3 py-2 text-[13px] text-[#6b4a00]">
                Figure not shown: {run.image_error}
              </p>
            )}
            {run.status === "success" && !run.stdout && run.columns.length === 0 && !run.image && !run.figure && !run.image_error && (
              <p className="px-4 py-6 text-[14px] text-[#55525e]">
                The code ran and produced no output. Print something, assign <code className="font-mono">result</code>, or draw a figure.
              </p>
            )}
          </>
        )}
      </div>
    </div>
  );
}

function ResultTable({ run }: { run: SandboxRun }) {
  if (run.rows.length === 0) {
    return <p className="px-4 py-6 text-[14px] text-[#55525e]">The query ran and returned no rows.</p>;
  }
  return (
    <table className="w-full border-separate border-spacing-0 text-left text-[13px]" translate="no">
      <thead>
        <tr>
          <th scope="col" className="sticky top-0 z-10 w-12 border-b border-[#e6e4eb] bg-[#f7f6fa] px-3 py-2 text-right text-[12px] font-medium tabular-nums text-[#6b6875]">
            #
          </th>
          {run.columns.map((c) => (
            <th
              key={c}
              scope="col"
              className="sticky top-0 z-10 whitespace-nowrap border-b border-[#e6e4eb] bg-[#f7f6fa] px-3 py-2 font-semibold text-[#1c1a22]"
            >
              {c}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {run.rows.map((row, i) => (
          <tr key={i} className="hover:bg-[#faf9fc]">
            <td className="border-b border-[#f0eef4] px-3 py-1.5 text-right text-[12px] tabular-nums text-[#6b6875]">{i + 1}</td>
            {run.columns.map((c) => {
              const v = row[c];
              return (
                <td
                  key={c}
                  className={`max-w-[320px] truncate border-b border-[#f0eef4] px-3 py-1.5 ${
                    typeof v === "number" ? "text-right tabular-nums" : ""
                  } ${v === null ? "text-[#9a97a3]" : "text-[#1c1a22]"}`}
                  title={typeof v === "string" && v.length > 40 ? v : undefined}
                >
                  {v === null ? "null" : formatCell(v)}
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
