"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, Send, Square } from "lucide-react";
import { AnalysisChart } from "@/components/AnalysisChart";
import { CodeBlock, ThemePicker } from "@/components/CodeBlock";
import { CheckedBadge } from "@/components/CrossCheckCards";
import { InlineAnswer } from "@/components/InlineAnswer";
import { buildConversationHistory, useDataset } from "@/context/DatasetProvider";
import { querySqlAgentStream } from "@/lib/agentClient";
import { CHART_LABELS } from "@/lib/chartLabels";
import { pickChartKind } from "@/lib/queryEngine";
import type { AnalysisResult, ChartKind, Dataset } from "@/lib/types";

const sqlOf = (result: AnalysisResult) =>
  result.sql.replace(/^-- Answer query\s*\n/, "").split(/^-- Chart data query\s*$/m)[0]?.trim() ?? "";

/** A small chat that answers questions about one patient only. */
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
  const [chartKinds, setChartKinds] = useState<Record<string, ChartKind>>({});
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<string | null>(null);
  const [progress, setProgress] = useState<string | null>(null);
  const [error, setError] = useState<{ text: string; question: string } | null>(null);
  const scope = useMemo(() => ({ column: idColumn, id: patientId }), [idColumn, patientId]);
  const abort = useRef<AbortController | null>(null);
  const logRef = useRef<HTMLDivElement>(null);
  useEffect(() => () => abort.current?.abort(), []);
  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [thread.length, pending, error]);

  const starters = [
    "Summarize this patient's ICU stay",
    ...measures.slice(0, 2).map((m) => `How did ${m.replace(/_/g, " ")} change from day to day?`),
    "What were the highest and lowest values of each measurement?",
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
    } catch (err) {
      if (controller.signal.aborted) return;
      const message = err instanceof Error ? err.message : "";
      setError({
        question,
        text:
          message === "DATA_REVIEW_REQUIRED"
            ? "This cohort has suggested data fixes waiting for review. Re-import it to review them, then ask again."
            : /not mounted|upload it again/i.test(message)
              ? "The backend no longer has this dataset (it restarts empty). Re-import the cohort, then ask again."
              : message || "The SQL service could not be reached.",
      });
    } finally {
      if (abort.current === controller) {
        setBusy(false);
        setPending(null);
        setProgress(null);
      }
    }
  };

  const stop = () => abort.current?.abort();
  const stopNow = () => {
    stop();
    setBusy(false);
    setPending(null);
    setProgress(null);
  };

  return (
    <section aria-label="Ask about this patient" className="flex max-h-[calc(100vh-6rem)] flex-col overflow-hidden rounded-xl border border-[#e6e4eb] bg-white shadow-[0_1px_2px_rgba(28,26,34,0.04)]">
      <header className="border-b border-[#eeebf3] bg-[#faf9fc] px-4 py-3">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-[14px] font-semibold text-[#1c1a22]">Ask about this patient</h3>
          <span
            className="inline-flex items-center rounded-full bg-[#f1ecf8] px-2 py-0.5 font-mono text-[12px] font-medium text-[#3b1f66]"
            translate="no"
            title="Every answer is limited to this patient's rows"
          >
            {patientId}
          </span>
        </div>
        <p className="mt-1 text-[12px] leading-snug text-[#6b6875]">
          Ask in plain English. This uses the same query pipeline as Analysis Workspace, filtered to this patient&apos;s rows first.
          By default, the SQL agent answers and a separate checker reviews it. Raw rows aren&apos;t sent directly to the model;
          follow-ups may include earlier answer summaries and SQL as context.
        </p>
      </header>

      <div ref={logRef} role="log" aria-live="polite" aria-label="Patient questions and answers" className="min-h-[120px] flex-1 space-y-4 overflow-y-auto px-4 py-4">
        {thread.length === 0 && !pending && (
          <div>
            <p className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-[#6b6875]">
              Not sure what to ask? Start with one of these
            </p>
            <ul className="space-y-1.5" aria-label="Suggested questions">
              {starters.map((s) => (
                <li key={s}>
                  <button
                    type="button"
                    onClick={() => ask(s)}
                    disabled={busy}
                    className="group flex w-full items-center justify-between gap-2 rounded-lg border border-[#e6e4eb] bg-white px-3 py-2.5 text-left text-[13.5px] text-[#3d3a45] hover:border-[#c9b8e6] hover:bg-[#faf9fc] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[#4e2a84] disabled:opacity-60"
                  >
                    {s}
                    <ChevronRight className="h-4 w-4 shrink-0 text-[#9a97a3] group-hover:text-[#4e2a84]" aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}

        {thread.map((turn, index) => (
          <Turn
            key={turn.id}
            turn={turn}
            latest={index === thread.length - 1}
            kind={chartKinds[turn.id] ?? null}
            onKind={(kind) => setChartKinds((prev) => ({ ...prev, [turn.id]: kind }))}
          />
        ))}

        {pending && (
          <div className="space-y-2">
            <UserBubble text={pending} />
            <p aria-live="polite" className="flex items-center gap-2 text-[13px] text-[#55525e]">
              <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-[#d9cdee] border-t-[#4e2a84]" aria-hidden />
              {progress ?? "Reading your question…"}
            </p>
          </div>
        )}

        {error && (
          <div role="alert" className="space-y-2 rounded-lg border border-[#f0c4c4] bg-[#fdf1f1] px-3 py-2.5 text-[13px] text-[#7a1f1f]">
            <p>{error.text}</p>
            <button
              type="button"
              onClick={() => ask(error.question)}
              className="rounded-md border border-[#e3a9a9] bg-white px-2.5 py-1 text-[12.5px] font-medium text-[#7a1f1f] hover:bg-[#fff8f8]"
            >
              Try again
            </button>
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          ask(input);
        }}
        className="border-t border-[#eeebf3] bg-white p-3"
      >
        <div className="flex items-end gap-2 rounded-xl border border-[#d4d0dd] bg-white p-1.5 focus-within:border-[#4e2a84] focus-within:outline-2 focus-within:outline-offset-1 focus-within:outline-[#4e2a84]">
          <label className="flex-1">
            <span className="sr-only">Ask a question about this patient</span>
            <textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  ask(input);
                }
              }}
              rows={1}
              disabled={busy}
              placeholder={thread.length === 0 ? "For example: What was the highest heart rate?" : "Ask a follow-up question"}
              className="max-h-28 min-h-9 w-full resize-none bg-transparent px-2 py-1.5 text-[14px] text-[#1c1a22] outline-none placeholder:text-[#8a8794] disabled:text-[#8a8794]"
            />
          </label>
          {busy ? (
            <button
              type="button"
              onClick={stopNow}
              aria-label="Stop"
              className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#1c1a22] text-white hover:bg-[#3d3a45]"
            >
              <Square className="h-3.5 w-3.5" aria-hidden />
            </button>
          ) : (
            <button
              type="submit"
              disabled={!input.trim()}
              aria-label="Send question"
              className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#4e2a84] text-white hover:bg-[#3b1f66] disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Send className="h-4 w-4" aria-hidden />
            </button>
          )}
        </div>
        <p className="mt-1.5 px-1 text-[12px] text-[#6b6875]">Press Enter to send, Shift+Enter for a new line. Answers can take up to a minute.</p>
      </form>
    </section>
  );
}

function UserBubble({ text }: { text: string }) {
  return (
    <div className="flex justify-end">
      <p className="max-w-[88%] rounded-xl rounded-br-sm bg-[#4e2a84] px-3 py-2 text-[13.5px] leading-snug text-white">{text}</p>
    </div>
  );
}

function Turn({
  turn,
  latest,
  kind,
  onKind,
}: {
  turn: AnalysisResult;
  latest: boolean;
  kind: ChartKind | null;
  onKind: (kind: ChartKind) => void;
}) {
  const disagreed = turn.crossCheck?.status === "disagreed";
  const shownKind = turn.compatibleCharts.length > 0 ? pickChartKind(turn, kind ?? turn.chartKind) : null;
  const sql = sqlOf(turn);

  return (
    <div className="space-y-2">
      <UserBubble text={turn.question} />
      <div className="rounded-xl rounded-bl-sm border border-[#e6e4eb] bg-white px-3.5 py-3">
        {disagreed ? (
          <>
            <p className="text-[14px] font-semibold text-[#1c1a22]">{turn.headline}</p>
            <p className="mt-1 text-[13px] leading-relaxed text-[#55525e]">{turn.interpretation}</p>
          </>
        ) : (
          <>
            {turn.crossCheck?.status === "agreed" ? <CheckedBadge /> : null}
            <p className="text-[14px] font-semibold leading-snug text-[#1c1a22]">{turn.headline}</p>
            {turn.interpretation && <p className="mt-1 mb-3 text-[13px] leading-relaxed text-[#55525e]">{turn.interpretation}</p>}
            <InlineAnswer result={turn} moreHint="Open the SQL sandbox for every row." />

            {shownKind && (
              <details open={latest} className="mt-1 rounded-lg border border-[#eeebf3]">
                <summary className="cursor-pointer px-2.5 py-1.5 text-[12.5px] font-medium text-[#3d3a45]">Chart</summary>
                <div className="border-t border-[#eeebf3] p-2.5">
                  <div className="mb-2 flex flex-wrap gap-1" role="group" aria-label="Chart type">
                    {turn.compatibleCharts.map((k) => (
                      <button
                        key={k}
                        type="button"
                        aria-pressed={shownKind === k}
                        onClick={() => onKind(k)}
                        className={`rounded-md border px-2 py-0.5 text-[12px] font-semibold ${
                          shownKind === k ? "border-[#4e2a84] bg-[#4e2a84] text-white" : "border-[#e6e4eb] text-[#3d3a45] hover:border-[#c9b8e6]"
                        }`}
                      >
                        {CHART_LABELS[k]}
                      </button>
                    ))}
                  </div>
                  <div className="h-[220px]">
                    <AnalysisChart result={turn} chartKind={shownKind} engine="echarts" />
                  </div>
                </div>
              </details>
            )}

            {sql && sql !== "-- no sql returned" && (
              <details className="mt-2 rounded-lg border border-[#eeebf3] text-[12.5px]">
                <summary className="cursor-pointer px-2.5 py-1.5 font-medium text-[#3d3a45]">SQL (runs on this patient&apos;s rows only)</summary>
                <div className="flex justify-end border-t border-[#eeebf3] bg-[#faf9fc] px-2.5 py-1">
                  <ThemePicker />
                </div>
                <CodeBlock language="sql" code={sql} ariaLabel="Patient SQL" className="max-h-48 text-[12px]" />
              </details>
            )}
          </>
        )}
      </div>
    </div>
  );
}
