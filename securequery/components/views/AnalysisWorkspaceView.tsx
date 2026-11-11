"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useDataset } from "@/context/DatasetProvider";
import { AnalysisChart, KpiStrip } from "@/components/AnalysisChart";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import { canRate, sendDataTeamReport, sendFeedback } from "@/lib/agentClient";
import { pickChartKind, SUGGESTED_PROMPTS } from "@/lib/queryEngine";
import { friendlyAgentStatus, PIPELINE_STEPS, pipelineStepIndex } from "@/lib/agentProgressUi";
import { Check } from "lucide-react";
import type { AnalysisResult, ChartEngine, ChartKind } from "@/lib/types";

type InspectorTab = "chart" | "table" | "sql" | "method";

export function AnalysisWorkspaceView() {
  const {
    thread,
    ask,
    activeDataset,
    agentBusy,
    pendingQuestion,
    agentProgress,
  } = useDataset();
  const [input, setInput] = useState("");
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("chart");
  const [chartKind, setChartKind] = useState<ChartKind>("BAR");
  const [chartEngine, setChartEngine] = useState<ChartEngine>("echarts");
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const latest = thread[thread.length - 1] ?? null;
  const effectiveChart = latest
    ? pickChartKind(latest, chartKind)
    : chartKind;

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, [thread, pendingQuestion, agentBusy]);

  const tabs: { id: InspectorTab; label: string }[] = [
    { id: "chart", label: "Chart" },
    { id: "table", label: "Data Table" },
    { id: "sql", label: "SQL Query" },
    { id: "method", label: "Methodology" },
  ];

  const onRephrase = (q: string) => {
    setInput(q);
    inputRef.current?.focus();
  };

  const onSubmit = (q: string) => {
    const trimmed = q.trim();
    if (!trimmed || agentBusy) return;
    ask(trimmed);
    setInput("");
  };

  if (!activeDataset) {
    return (
      <NoDatasetPlaceholder title="Mount a cohort to run deterministic analyses" />
    );
  }

  return (
    <div className="flex h-full min-h-0">
      <section className="flex w-1/2 min-w-0 flex-col border-r border-[#e6e4eb] bg-[#fafafb]">
        <div className="border-b border-[#e6e4eb] bg-white px-5 py-3">
          <h2 className="text-[16px] font-semibold text-[#1c1a22]">
            Analysis chat
          </h2>
          <p className="text-[14px] text-[#6b6875]">
            Ask in plain language; answers appear here when the agent finishes.
          </p>
        </div>

        <div
          ref={scrollRef}
          className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-4"
        >
          {thread.length === 0 && !pendingQuestion && (
            <div className="mx-auto mt-6 flex max-w-md flex-col items-center gap-3 text-center">
              <ol className="flex flex-wrap items-center justify-center gap-2 text-[13px] text-[#3d3a45]">
                {["Pick a cohort", "Ask a question", "Verify in the inspector"].map((label, stepIndex) => (
                  <li key={label} className="flex items-center gap-2">
                    {stepIndex > 0 && <span aria-hidden className="h-0.5 w-4 bg-[#e4daf2]" />}
                    <span className="flex h-6 w-6 items-center justify-center rounded-full bg-[#f1ecf8] text-[12px] font-semibold text-[#4e2a84]">
                      {stepIndex + 1}
                    </span>
                    {label}
                  </li>
                ))}
              </ol>
              <p className="text-[13px] text-[#6b6875]">
                Ask a question or pick a suggested prompt below.
              </p>
            </div>
          )}

          {thread.map((msg) => (
            <ChatTurn key={msg.id} msg={msg} onRephrase={onRephrase} />
          ))}

          {pendingQuestion && (
            <>
              <UserBubble text={pendingQuestion} />
              <AssistantLoadingBubble progress={agentProgress} />
            </>
          )}
        </div>

        <div className="border-t border-[#e6e4eb] bg-white p-3">
          <div className="mb-2.5 flex flex-wrap gap-1.5">
            {SUGGESTED_PROMPTS.map((p) => (
              <button
                key={p}
                type="button"
                disabled={agentBusy}
                onClick={() => onSubmit(p)}
                className="rounded-full border border-[#e4daf2] bg-[#faf8fd] px-3 py-1.5 text-left text-[13px] text-[#3d3a45] hover:border-[#4e2a84] hover:bg-[#f1ecf8] disabled:opacity-50"
              >
                {p}
              </button>
            ))}
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              onSubmit(input);
            }}
            className="flex gap-2"
          >
            <input
              ref={inputRef}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask a question"
              disabled={agentBusy}
              aria-label="Ask a question"
              className="h-10 flex-1 rounded-lg border border-[#d4d0dd] px-3 text-[14px] outline-none focus:border-[#4e2a84] disabled:bg-[#fafafb]"
            />
            <button
              type="submit"
              disabled={agentBusy || !input.trim()}
              className="h-10 rounded-lg bg-[#4e2a84] px-[18px] text-[14px] font-semibold text-white hover:bg-[#3b1f66] disabled:opacity-50"
            >
              Send
            </button>
          </form>
        </div>
      </section>

      <section className="flex w-1/2 min-w-0 flex-col bg-white">
        <div className="flex items-center justify-between border-b border-[#e6e4eb] px-4 py-2">
          <h2 className="text-[14px] font-semibold text-[#1c1a22]">
            Verification inspector
          </h2>
          {latest && (
            <div className="flex flex-wrap items-center justify-end gap-2">
              {latest.compatibleCharts.length > 0 && (
                <div className="flex gap-0.5 rounded-lg bg-[#f3effa] p-0.5" role="group" aria-label="Chart renderer">
                  {([
                    ["echarts", "ECharts"],
                    ["plotly", "Plotly"],
                  ] as const).map(([engine, label]) => (
                    <button
                      key={engine}
                      type="button"
                      aria-pressed={chartEngine === engine}
                      onClick={() => setChartEngine(engine)}
                      className={`rounded-md px-2.5 py-0.5 text-[11px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
                        chartEngine === engine
                          ? "bg-white font-semibold text-[#4e2a84] shadow-[0_1px_2px_rgba(78,42,132,0.15)]"
                          : "text-[#55525e]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              )}
              <div className="flex gap-1" role="group" aria-label="Chart type">
                {latest.compatibleCharts.map((k) => (
                  <button
                    key={k}
                    type="button"
                    aria-pressed={effectiveChart === k}
                    onClick={() => setChartKind(k)}
                    className={`rounded-md border px-2 py-0.5 text-[11px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
                      effectiveChart === k
                        ? "border-[#4e2a84] bg-[#4e2a84] text-white"
                        : "border-[#e6e4eb] text-[#3d3a45] hover:border-[#c9b8e6]"
                    }`}
                  >
                    {k}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="flex border-b border-[#e6e4eb]" role="tablist">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={inspectorTab === t.id}
              onClick={() => setInspectorTab(t.id)}
              className={`px-4 py-2.5 text-[13px] ${
                inspectorTab === t.id
                  ? "font-semibold text-[#4e2a84] shadow-[inset_0_-2px_0_#4e2a84]"
                  : "text-[#6b6875] hover:text-[#1c1a22]"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        <div className="min-h-0 flex-1 overflow-auto p-4">
          {!latest ? (
            <p className="rounded-xl border border-dashed border-[#e4daf2] bg-[#faf8fd] p-6 text-center text-[13px] text-[#6b6875]">
              Run an analysis to inspect charts, SQL, and methodology.
            </p>
          ) : inspectorTab === "chart" ? (
            <div className="h-64 md:h-80">
              {latest.compatibleCharts.length > 0 && latest.chartData.length > 0 ? (
                <AnalysisChart
                  result={latest}
                  chartKind={effectiveChart}
                  engine={chartEngine}
                />
              ) : (
                <p className="flex h-full items-center justify-center rounded-xl border border-[#fde68a] bg-[#fffbeb] p-6 text-center text-[13px] text-[#78350f]">
                  {latest.taskType === "sql_only"
                    ? "This request was classified as SQL only. Open the Data Table or SQL Query tab."
                    : "This answer has no chart-ready data. Open the Data Table or SQL Query tab."}
                </p>
              )}
            </div>
          ) : inspectorTab === "table" ? (
            <SummaryTable result={latest} />
          ) : inspectorTab === "sql" ? (
            <pre className="overflow-x-auto rounded-xl border border-[#e6e4eb] bg-[#1c1a22] p-4 font-mono text-[12.5px] leading-relaxed text-[#ede9fe]">
              {latest.sql}
            </pre>
          ) : (
            <MethodologyPanel result={latest} />
          )}
        </div>
      </section>
    </div>
  );
}

function UserBubble({ text }: { text: string }) {
  return (
    <div className="flex justify-end gap-2">
      <div className="max-w-[min(85%,28rem)] rounded-[1.25rem] rounded-br-md bg-[#4e2a84] px-4 py-2.5 text-[14px] leading-relaxed text-white">
        {text}
      </div>
    </div>
  );
}

function AgentAvatar() {
  return (
    <div
      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#4e2a84] text-[10px] font-semibold tracking-tight text-white"
      aria-hidden
    >
      AI
    </div>
  );
}

function AssistantMessageRow({
  children,
  label = "Assistant",
}: {
  children: ReactNode;
  label?: string;
}) {
  return (
    <div className="flex justify-start gap-2.5">
      <AgentAvatar />
      <div className="min-w-0 max-w-[min(90%,32rem)]">
        <p className="mb-1 pl-1 text-[12px] font-medium text-[#6b6875]">
          {label}
        </p>
        <div className="rounded-[1.25rem] rounded-tl-md border border-[#e6e4eb] bg-white px-4 py-3.5 shadow-[0_1px_2px_rgba(40,20,80,0.05)]">
          {children}
        </div>
      </div>
    </div>
  );
}

function AssistantLoadingBubble({
  progress,
}: {
  progress: { message: string; phase: string } | null;
}) {
  const phase = progress?.phase ?? "start";
  const current = pipelineStepIndex(phase);
  const status = progress
    ? friendlyAgentStatus(progress.message, progress.phase)
    : "Got it — reviewing your question and cohort context.";

  return (
    <div className="flex justify-start gap-2.5">
      <AgentAvatar />
      <div
        className="space-y-3 rounded-[1.25rem] rounded-tl-md border border-[#e6e4eb] bg-white px-4 py-3.5 shadow-[0_1px_2px_rgba(40,20,80,0.05)]"
        role="status"
        aria-live="polite"
      >
        <p className="text-[14px] text-[#3d3a45]">{status}</p>
        <ol className="flex flex-wrap items-center gap-1.5">
          {PIPELINE_STEPS.map((step, stepIndex) => {
            const done = stepIndex < current;
            const active = stepIndex === current;
            return (
              <li key={step.id} className="flex items-center gap-1.5">
                {stepIndex > 0 && (
                  <span
                    aria-hidden
                    className={`h-0.5 w-4 ${done || active ? "bg-[#15803d]" : "bg-[#e6e4eb]"}`}
                  />
                )}
                <span
                  className={`flex items-center gap-1.5 text-[13px] ${
                    done
                      ? "font-semibold text-[#15803d]"
                      : active
                        ? "font-bold text-[#4e2a84]"
                        : "text-[#6b6875]"
                  }`}
                >
                  <span
                    className={`flex h-5 w-5 items-center justify-center rounded-full text-[11px] ${
                      done
                        ? "bg-[#15803d] text-white"
                        : active
                          ? "animate-pulse bg-[#4e2a84] text-white shadow-[0_0_0_4px_#e4daf2]"
                          : "bg-[#edeaf3] text-[#6b6875]"
                    }`}
                  >
                    {done ? <Check className="h-3 w-3" strokeWidth={3} /> : stepIndex + 1}
                  </span>
                  {step.label}
                </span>
              </li>
            );
          })}
        </ol>
      </div>
    </div>
  );
}

function ChatTurn({
  msg,
  onRephrase,
}: {
  msg: AnalysisResult;
  onRephrase: (question: string) => void;
}) {
  return (
    <div className="space-y-3">
      <UserBubble text={msg.question} />
      <AssistantMessageRow>
        {msg.crossCheck?.status === "disagreed" ? (
          <CannotVerifyCard msg={msg} onRephrase={onRephrase} />
        ) : (
          <>
            {msg.crossCheck?.status === "agreed" ? (
              <p className="mb-2 inline-flex items-center gap-1.5 rounded-full border border-[#bbf7d0] bg-[#f0fdf4] px-2.5 py-0.5 text-[12px] font-medium text-[#166534]">
                <span aria-hidden>✓</span> Checked by two independent methods
              </p>
            ) : null}
            <h3 className="mb-1.5 text-[15px] font-semibold leading-snug text-[#1c1a22]">
              {msg.headline}
            </h3>
            <p className="mb-3 text-[14px] leading-relaxed text-[#3d3a45]">
              {msg.interpretation}
            </p>
            <KpiStrip kpis={msg.kpis} />
            {canRate(msg) ? <RateAnswer msg={msg} /> : null}
          </>
        )}
      </AssistantMessageRow>
    </div>
  );
}

type RatingState = "idle" | "sending" | "up" | "down" | "failed";

const RATING_MESSAGE: Record<RatingState, string> = {
  idle: "Was this answer right?",
  sending: "Saving…",
  up: "Thanks. Saved as an example for similar questions.",
  down: "Thanks. Sent to the data team.",
  failed: "Couldn't save. Try again.",
};

/** Thumbs on a checked answer: up teaches the SQL agent, down goes to the data team. */
function RateAnswer({ msg }: { msg: AnalysisResult }) {
  const [rating, setRating] = useState<RatingState>("idle");
  const done = rating === "up" || rating === "down";

  const rate = async (choice: "up" | "down") => {
    setRating("sending");
    const saved = await sendFeedback({ question: msg.question, sql: msg.answerSql ?? "", rating: choice });
    setRating(saved ? choice : "failed");
  };

  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 text-[12px] text-[#3d3a45]">
      <span>{RATING_MESSAGE[rating]}</span>
      {done ? null : (
        <>
          <button
            type="button"
            onClick={() => rate("up")}
            disabled={rating === "sending"}
            className="h-7 rounded-lg border border-[#e5e7eb] bg-white px-2.5 hover:border-[#4e2a84] disabled:opacity-60"
          >
            👍 Helpful
          </button>
          <button
            type="button"
            onClick={() => rate("down")}
            disabled={rating === "sending"}
            className="h-7 rounded-lg border border-[#e5e7eb] bg-white px-2.5 hover:border-[#4e2a84] disabled:opacity-60"
          >
            👎 Not right
          </button>
        </>
      )}
    </div>
  );
}

type ReportState = "idle" | "sending" | "sent" | "failed";

const REPORT_LABEL: Record<ReportState, string> = {
  idle: "Send to data team",
  sending: "Sending…",
  sent: "Sent to data team",
  failed: "Couldn't send. Try again",
};

/** Shown when the two checks never agreed. Deliberately has no number, table or chart. */
function CannotVerifyCard({
  msg,
  onRephrase,
}: {
  msg: AnalysisResult;
  onRephrase: (question: string) => void;
}) {
  const [report, setReport] = useState<ReportState>("idle");

  const onReport = async () => {
    setReport("sending");
    const saved = await sendDataTeamReport({
      question: msg.question,
      reason: msg.crossCheck?.reason ?? null,
      sql: msg.sql,
    });
    setReport(saved ? "sent" : "failed");
  };

  return (
    <div className="space-y-3">
      <h3 className="text-[15px] font-semibold leading-snug text-[#1c1a22]">
        I couldn&apos;t verify this answer
      </h3>
      <p className="text-[14px] leading-relaxed text-[#3d3a45]">{msg.interpretation}</p>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => onRephrase(msg.question)}
          className="h-8 rounded-lg bg-[#4e2a84] px-3 text-[13px] font-semibold text-white hover:bg-[#3b1f66]"
        >
          Rephrase
        </button>
        <button
          type="button"
          onClick={onReport}
          disabled={report === "sending" || report === "sent"}
          className="h-8 rounded-md border border-[#e5e7eb] bg-white px-3 text-[13px] text-[#1c1a22] hover:border-[#4e2a84] disabled:opacity-60"
        >
          {REPORT_LABEL[report]}
        </button>
      </div>
      <details className="text-[12px] text-[#6b7280]">
        <summary className="cursor-pointer select-none">Show SQL</summary>
        <pre className="mt-2 overflow-x-auto border border-[#e5e7eb] bg-[#f8f9fa] p-2 font-mono text-[12px] text-[#111827]">
          {msg.sql}
        </pre>
      </details>
    </div>
  );
}

function SummaryTable({ result }: { result: AnalysisResult }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-[#e6e4eb]">
      <table className="w-full text-left text-[13px]">
        <thead className="bg-[#f7f6fa]">
          <tr>
            {result.tableColumns.map((c) => (
              <th key={c} scope="col" className="px-3 py-2 text-[12px] font-semibold text-[#55525e]">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {result.tableRows.map((row, rowIndex) => (
            <tr key={rowIndex} className="border-t border-[#f1eef6] even:bg-[#fbfafd]">
              {result.tableColumns.map((c) => (
                <td key={c} className="px-3 py-2 tabular-nums text-[#1c1a22]">
                  {String(row[c] ?? "")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function MethodologyPanel({ result }: { result: AnalysisResult }) {
  const rows = [
    ["Test", result.methodology.testName],
    ["Test statistic", result.methodology.testStatistic],
    ["Degrees of freedom", result.methodology.degreesOfFreedom],
    ["Variable roles", result.methodology.variableRoles],
  ];
  return (
    <dl className="divide-y divide-[#f1eef6] rounded-xl border border-[#e6e4eb]">
      {rows.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[160px_1fr] gap-3 px-4 py-3 text-[14px]">
          <dt className="text-[#6b6875]">{k}</dt>
          <dd className="text-[#1c1a22]">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
