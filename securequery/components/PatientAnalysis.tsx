"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Send } from "lucide-react";
import { AnalysisChart } from "@/components/AnalysisChart";
import { CodeBlock, ThemePicker } from "@/components/CodeBlock";
import { buildConversationHistory, useDataset } from "@/context/DatasetProvider";
import { querySqlAgentStream } from "@/lib/agentClient";
import { CHART_LABELS } from "@/lib/chartLabels";
import { pickChartKind } from "@/lib/queryEngine";
import type { AnalysisResult, ChartKind, Dataset } from "@/lib/types";

/** A small analysis workspace that answers questions about one patient only. */
export function PatientAnalysis({
  dataset,
  idColumn,
  patientId,
  measures,
}: {
  dataset: Dataset;
  idColumn: string;
  patientId: string;
  /** Human-readable names of this patient's changing measurements, for starter questions. */
  measures: string[];
}) {
  const { ensureAgentDataset } = useDataset();
  const [thread, setThread] = useState<AnalysisResult[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [chartKind, setChartKind] = useState<ChartKind | null>(null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<string | null>(null);
  const [progress, setProgress] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const scope = useMemo(() => ({ column: idColumn, id: patientId }), [idColumn, patientId]);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);

  const starters = [
    "Summarize this patient's stay",
    ...measures.slice(0, 2).map((m) => `How did ${m} change over time?`),
    "What are the highest and lowest values of each measurement?",
  ];

  const ask = async (raw: string) => {
    const question = raw.trim();
    if (!question || busy) return;
    const controller = new AbortController();
    abort.current = controller;
    setBusy(true);
    setPending(question);
    setError(null);
    setProgress(null);
    setInput("");
    try {
      await ensureAgentDataset();
      const result = await querySqlAgentStream(
        dataset.id,
        question,
        (message) => setProgress(message),
        buildConversationHistory(thread, question),
        { scope, signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      setThread((prev) => [...prev, result]);
      setSelected(result.id);
      setChartKind(null);
    } catch (err) {
      if (controller.signal.aborted) return;
      const message = err instanceof Error ? err.message : "";
      setError(
        message === "DATA_REVIEW_REQUIRED"
          ? "This cohort has suggested data fixes waiting for review. Re-import it to review them, then ask again."
          : /not mounted|upload it again/i.test(message)
            ? "The backend no longer has this dataset (it restarts empty). Re-import the cohort, then ask again."
            : message || "The SQL service could not be reached.",
      );
    } finally {
      if (abort.current === controller) {
        setBusy(false);
        setPending(null);
        setProgress(null);
      }
    }
  };

  const current = thread.find((t) => t.id === selected) ?? thread[thread.length - 1] ?? null;
  const shownKind = current && current.compatibleCharts.length > 0 ? pickChartKind(current, chartKind ?? current.chartKind) : null;
  const sqlText = current?.sql.replace(/^-- Answer query\s*\n/, "").split(/^-- Chart data query\s*$/m)[0]?.trim() ?? "";

  return (
    <section aria-label="Ask about this patient" className="flex flex-col rounded-lg border border-[#e6e4eb] bg-white">
      <div className="border-b border-[#eeebf3] px-4 py-3">
        <h3 className="text-[13px] font-semibold text-[#1c1a22]">Ask about this patient</h3>
        <p className="mt-0.5 text-[12px] leading-snug text-[#6b6875]">
          Answers use only this patient&apos;s rows. The model sees your question and the schema, not their values.
        </p>
      </div>

      <div className="space-y-3 px-4 py-3">
        {thread.length === 0 && !pending && (
          <div className="flex flex-wrap gap-1.5" aria-label="Suggested questions">
            {starters.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => ask(s)}
                disabled={busy}
                className="rounded-md border border-[#e6e4eb] bg-[#faf9fc] px-2.5 py-1.5 text-left text-[12.5px] text-[#3d3a45] hover:border-[#c9b8e6] disabled:opacity-60"
              >
                {s}
              </button>
            ))}
          </div>
        )}

        {thread.length > 0 && (
          <ul className="space-y-1" aria-label="Questions asked">
            {thread.map((t) => (
              <li key={t.id}>
                <button
                  type="button"
                  onClick={() => {
                    setSelected(t.id);
                    setChartKind(null);
                  }}
                  aria-current={current?.id === t.id ? "true" : undefined}
                  className={`block w-full truncate rounded-md px-2.5 py-1.5 text-left text-[13px] ${
                    current?.id === t.id ? "bg-[#f3effa] font-semibold text-[#4e2a84]" : "text-[#3d3a45] hover:bg-[#f7f6fa]"
                  }`}
                >
                  {t.question}
                </button>
              </li>
            ))}
          </ul>
        )}

        {pending && (
          <p aria-live="polite" className="text-[13px] text-[#55525e]">
            <span className="font-medium text-[#1c1a22]">{pending}</span>
            <span className="ml-2">{progress ?? "Working…"}</span>
          </p>
        )}
        {error && (
          <p role="alert" className="rounded-md border border-[#f0c4c4] bg-[#fdf1f1] px-3 py-2 text-[13px] text-[#7a1f1f]">
            {error}
          </p>
        )}

        {current && (
          <div className="space-y-3 border-t border-[#eeebf3] pt-3">
            <div>
              <p className="text-[14px] font-semibold text-[#1c1a22]">{current.headline}</p>
              {current.interpretation && <p className="mt-1 text-[13px] leading-relaxed text-[#55525e]">{current.interpretation}</p>}
            </div>

            {shownKind && (
              <div>
                <div className="mb-2 flex flex-wrap gap-1" role="group" aria-label="Chart type">
                  {current.compatibleCharts.map((k) => (
                    <button
                      key={k}
                      type="button"
                      aria-pressed={shownKind === k}
                      onClick={() => setChartKind(k)}
                      className={`rounded-md border px-2 py-0.5 text-[12px] font-semibold ${
                        shownKind === k ? "border-[#4e2a84] bg-[#4e2a84] text-white" : "border-[#e6e4eb] text-[#3d3a45] hover:border-[#c9b8e6]"
                      }`}
                    >
                      {CHART_LABELS[k]}
                    </button>
                  ))}
                </div>
                <div className="h-[220px]">
                  <AnalysisChart result={current} chartKind={shownKind} engine="echarts" />
                </div>
              </div>
            )}

            {current.tableRows.length > 0 && (
              <div className="max-h-48 overflow-auto rounded-md border border-[#eeebf3]">
                <table className="w-full border-separate border-spacing-0 text-left text-[12.5px]" translate="no">
                  <thead>
                    <tr>
                      {current.tableColumns.map((c) => (
                        <th key={c} scope="col" className="sticky top-0 whitespace-nowrap border-b border-[#e6e4eb] bg-[#f7f6fa] px-2.5 py-1.5 font-semibold text-[#1c1a22]">
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {current.tableRows.slice(0, 50).map((row, i) => (
                      <tr key={i}>
                        {current.tableColumns.map((c) => (
                          <td key={c} className={`border-b border-[#f0eef4] px-2.5 py-1 ${typeof row[c] === "number" ? "text-right tabular-nums" : ""}`}>
                            {row[c] === null || row[c] === undefined ? "—" : String(row[c])}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {sqlText && sqlText !== "-- no sql returned" && (
              <details className="rounded-md border border-[#eeebf3] text-[12.5px]">
                <summary className="cursor-pointer px-2.5 py-1.5 font-medium text-[#3d3a45]">SQL (runs on this patient&apos;s rows only)</summary>
                <div className="flex justify-end border-t border-[#eeebf3] bg-[#faf9fc] px-2.5 py-1">
                  <ThemePicker />
                </div>
                <CodeBlock language="sql" code={sqlText} ariaLabel="Patient SQL" className="max-h-48 text-[12px]" />
              </details>
            )}
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          ask(input);
        }}
        className="flex gap-2 border-t border-[#eeebf3] p-3"
      >
        <label className="flex-1">
          <span className="sr-only">Ask a question about this patient</span>
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={busy}
            autoComplete="off"
            placeholder="Ask about this patient…"
            className="h-10 w-full rounded-lg border border-[#d4d0dd] bg-white px-3 text-[14px] text-[#1c1a22] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84] disabled:bg-[#f7f6fa]"
          />
        </label>
        <button
          type="submit"
          disabled={busy || !input.trim()}
          aria-label="Send question"
          className="inline-flex h-10 w-10 items-center justify-center rounded-lg bg-[#4e2a84] text-white hover:bg-[#3b1f66] disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Send className="h-4 w-4" aria-hidden />
        </button>
      </form>
    </section>
  );
}
