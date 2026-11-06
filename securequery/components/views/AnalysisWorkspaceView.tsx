"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useDataset } from "@/context/DatasetProvider";
import { AnalysisChart, KpiStrip } from "@/components/AnalysisChart";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import { sendDataTeamReport } from "@/lib/agentClient";
import { pickChartKind, SUGGESTED_PROMPTS } from "@/lib/queryEngine";
import type { AnalysisResult, ChartEngine, ChartKind } from "@/lib/types";

type InspectorTab = "chart" | "table" | "sql" | "method";

export function AnalysisWorkspaceView() {
  const {
    thread,
    ask,
    activeDataset,
    agentBusy,
    pendingQuestion,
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
      <section className="flex w-1/2 min-w-0 flex-col border-r border-[#e5e7eb] bg-[#f3f4f6]">
        <div className="border-b border-[#e5e7eb] bg-white px-5 py-3">
          <h2 className="text-[16px] font-semibold text-[#111827]">
            Analysis chat
          </h2>
          <p className="text-[14px] text-[#6b7280]">
            Ask in plain language; answers appear here when the agent finishes.
          </p>
        </div>

        <div
          ref={scrollRef}
          className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-4"
        >
          {thread.length === 0 && !pendingQuestion && (
            <p className="text-center text-[13px] text-[#6b7280]">
              Ask a question or pick a suggested prompt below.
            </p>
          )}

          {thread.map((msg) => (
            <ChatTurn key={msg.id} msg={msg} onRephrase={onRephrase} />
          ))}

          {pendingQuestion && (
            <>
              <UserBubble text={pendingQuestion} />
              <AssistantLoadingBubble />
            </>
          )}
        </div>

        <div className="border-t border-[#e5e7eb] bg-white p-3">
          <div className="mb-2 flex flex-wrap gap-1">
            {SUGGESTED_PROMPTS.map((p) => (
              <button
                key={p}
                type="button"
                disabled={agentBusy}
                onClick={() => onSubmit(p)}
                className="border border-[#e5e7eb] bg-[#f8f9fa] px-2 py-1 text-left text-[11px] text-[#374151] hover:border-[#111827] disabled:opacity-50"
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
              placeholder="Natural-language clinical question…"
              disabled={agentBusy}
              className="h-9 flex-1 rounded-md border border-[#e5e7eb] px-3 text-[13px] outline-none focus:border-[#111827] disabled:bg-[#f9fafb]"
            />
            <button
              type="submit"
              disabled={agentBusy || !input.trim()}
              className="h-9 rounded-md border border-[#111827] bg-[#111827] px-4 text-[13px] text-white disabled:opacity-50"
            >
              Send
            </button>
          </form>
        </div>
      </section>

      <section className="flex w-1/2 min-w-0 flex-col bg-white">
        <div className="flex items-center justify-between border-b border-[#e5e7eb] px-4 py-2">
          <h2 className="text-[13px] font-semibold text-[#111827]">
            Verification inspector
          </h2>
          {latest && (
            <div className="flex flex-wrap items-center justify-end gap-2">
              {latest.compatibleCharts.length > 0 && (
                <div className="flex gap-1" role="group" aria-label="Chart renderer">
                  {([
                    ["echarts", "ECharts"],
                    ["plotly", "Plotly"],
                  ] as const).map(([engine, label]) => (
                    <button
                      key={engine}
                      type="button"
                      aria-pressed={chartEngine === engine}
                      onClick={() => setChartEngine(engine)}
                      className={`border px-1.5 py-0.5 text-[10px] hover:border-[#6b7280] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111827] ${
                        chartEngine === engine
                          ? "border-[#111827] bg-[#111827] text-white"
                          : "border-[#e5e7eb] text-[#374151]"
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
                    className={`border px-1.5 py-0.5 font-mono text-[10px] hover:border-[#6b7280] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111827] ${
                      effectiveChart === k
                        ? "border-[#111827] bg-[#111827] text-white"
                        : "border-[#e5e7eb] text-[#374151]"
                    }`}
                  >
                    {k}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="flex border-b border-[#e5e7eb]">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setInspectorTab(t.id)}
              className={`px-4 py-2 text-[12px] ${
                inspectorTab === t.id
                  ? "border-b-2 border-[#111827] font-medium text-[#111827]"
                  : "text-[#6b7280]"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        <div className="min-h-0 flex-1 overflow-auto p-4">
          {!latest ? (
            <p className="text-[13px] text-[#6b7280]">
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
                <p className="flex h-full items-center justify-center text-[13px] text-[#6b7280]">
                  {latest.taskType === "sql_only"
                    ? "This request was classified as SQL only. Open the Data Table or SQL Query tab."
                    : "This answer has no chart-ready data. Open the Data Table or SQL Query tab."}
                </p>
              )}
            </div>
          ) : inspectorTab === "table" ? (
            <SummaryTable result={latest} />
          ) : inspectorTab === "sql" ? (
            <pre className="overflow-x-auto border border-[#e5e7eb] bg-[#f8f9fa] p-3 font-mono text-[12px] text-[#111827]">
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
      <div className="max-w-[min(85%,28rem)] rounded-[1.25rem] rounded-br-md bg-[#111827] px-4 py-2.5 text-[14px] leading-relaxed text-white">
        {text}
      </div>
    </div>
  );
}

function AgentAvatar() {
  return (
    <div
      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#111827] text-[10px] font-semibold tracking-tight text-white"
      aria-hidden
    >
      AI
    </div>
  );
}

function TypingIndicator() {
  return (
    <div className="inline-flex items-center gap-1.5 px-0.5 py-0.5" aria-hidden>
      {[0, 160, 320].map((delay) => (
        <span
          key={delay}
          className="chat-typing-dot h-2 w-2 rounded-full bg-[#9ca3af]"
          style={{ animationDelay: `${delay}ms` }}
        />
      ))}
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
        <p className="mb-1 pl-1 text-[12px] font-medium text-[#6b7280]">
          {label}
        </p>
        <div className="rounded-[1.25rem] rounded-tl-md border border-[#e5e7eb] bg-white px-4 py-3 shadow-[0_1px_2px_rgba(0,0,0,0.04)]">
          {children}
        </div>
      </div>
    </div>
  );
}

function AssistantLoadingBubble() {
  return (
    <div className="flex justify-start gap-2.5">
      <AgentAvatar />
      <div
        className="rounded-[1.25rem] rounded-tl-md border border-[#e5e7eb] bg-[#f9fafb] px-4 py-2.5 shadow-[0_1px_2px_rgba(0,0,0,0.04)]"
        role="status"
        aria-label="Assistant is typing"
      >
        <TypingIndicator />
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
            <h3 className="mb-1.5 text-[15px] font-semibold leading-snug text-[#111827]">
              {msg.headline}
            </h3>
            <p className="mb-3 text-[14px] leading-relaxed text-[#374151]">
              {msg.interpretation}
            </p>
            <KpiStrip kpis={msg.kpis} />
          </>
        )}
      </AssistantMessageRow>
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
      <h3 className="text-[15px] font-semibold leading-snug text-[#111827]">
        I couldn&apos;t verify this answer
      </h3>
      <p className="text-[14px] leading-relaxed text-[#374151]">{msg.interpretation}</p>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => onRephrase(msg.question)}
          className="h-8 rounded-md border border-[#111827] bg-[#111827] px-3 text-[13px] text-white"
        >
          Rephrase
        </button>
        <button
          type="button"
          onClick={onReport}
          disabled={report === "sending" || report === "sent"}
          className="h-8 rounded-md border border-[#e5e7eb] bg-white px-3 text-[13px] text-[#111827] hover:border-[#111827] disabled:opacity-60"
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
    <div className="overflow-x-auto border border-[#e5e7eb]">
      <table className="w-full text-left text-[12px]">
        <thead className="border-b border-[#e5e7eb] bg-[#f8f9fa]">
          <tr>
            {result.tableColumns.map((c) => (
              <th key={c} className="px-2 py-1.5 font-medium text-[#374151]">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {result.tableRows.map((row, i) => (
            <tr key={i} className="border-b border-[#e5e7eb]">
              {result.tableColumns.map((c) => (
                <td key={c} className="px-2 py-1.5 font-mono text-[#111827]">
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
    <dl className="space-y-2 border border-[#e5e7eb] p-3">
      {rows.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[140px_1fr] gap-2 text-[13px]">
          <dt className="text-[#6b7280]">{k}</dt>
          <dd className="font-mono text-[#111827]">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
