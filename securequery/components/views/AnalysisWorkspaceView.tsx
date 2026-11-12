"use client";

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useDataset } from "@/context/DatasetProvider";
import { AnalysisChart, KpiStrip } from "@/components/AnalysisChart";
import { CodeBlock, ThemePicker } from "@/components/CodeBlock";
import { surfaceStyle, useCodeTheme } from "@/lib/codeThemes";
import { PythonCodePanel, type PythonSnippet } from "@/components/PythonCodePanel";
import { NoDatasetPlaceholder } from "@/components/NoDatasetPlaceholder";
import { CHART_LABELS } from "@/lib/chartLabels";
import { pickChartKind, SUGGESTED_PROMPTS } from "@/lib/queryEngine";
import { hasRealSql, primarySqlFromResult, stashSandboxDraft } from "@/lib/sandbox";
import { formatSql, sqlLinesToText } from "@/lib/sqlFormat";
import { suggestQuestions } from "@/lib/suggestedQuestions";
import { downloadTextFile } from "@/lib/csv";
import { friendlyAgentStatus, PIPELINE_STEPS, pipelineStepIndex } from "@/lib/agentProgressUi";
import { Check, Pin, X } from "lucide-react";
import type {
  AnalysisResult,
  ChartEngine,
  ChartKind,
  ChartViewSpec,
} from "@/lib/types";

type InspectorTab = "chart" | "table" | "sql" | "python" | "method";

export function AnalysisWorkspaceView() {
  const {
    thread,
    ask,
    activeDataset,
    agentBusy,
    pendingQuestion,
    agentProgress,
    setNav,
    pins,
    togglePin,
  } = useDataset();
  const [input, setInput] = useState("");
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("chart");
  // null = user has not chosen; keep their pick across follow-ups when compatible.
  const [chartKind, setChartKind] = useState<ChartKind | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [seenNewestId, setSeenNewestId] = useState<string | null>(null);
  const [panelChartKinds, setPanelChartKinds] = useState<
    Partial<Record<number, ChartKind>>
  >({});
  const [chartEngine, setChartEngine] = useState<ChartEngine>("echarts");
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [copied, setCopied] = useState(false);
  const suggestions = useMemo(() => {
    const fromSchema = activeDataset ? suggestQuestions(activeDataset) : [];
    return fromSchema.length > 0 ? fromSchema : [...SUGGESTED_PROMPTS];
  }, [activeDataset]);

  // "/" jumps to the question box, like search fields elsewhere.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing = target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT" || target.isContentEditable);
      if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey) {
        event.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const newest = thread[thread.length - 1] ?? null;
  // A new answer snaps the inspector back to it (adjust state during render).
  if ((newest?.id ?? null) !== seenNewestId) {
    setSeenNewestId(newest?.id ?? null);
    setSelectedId(null);
  }
  // The answer shown in the inspector: a chosen earlier turn, else the newest.
  const latest =
    (selectedId && thread.find((m) => m.id === selectedId)) || newest;
  const viewingEarlier = latest !== null && latest !== newest;
  const chartPanels: ChartViewSpec[] =
    latest?.chartViews && latest.chartViews.length > 0
      ? latest.chartViews
      : latest && latest.compatibleCharts.length > 0
        ? [
            {
              chartKind: latest.chartKind,
              compatibleCharts: latest.compatibleCharts,
              chartXKey: latest.chartXKey,
              chartYKey: latest.chartYKey,
              chartSeriesKey: latest.chartSeriesKey,
              chartLowerKey: latest.chartLowerKey,
              chartUpperKey: latest.chartUpperKey,
              chartReferenceValue: latest.chartReferenceValue,
              chartLogScale: latest.chartLogScale,
              chartXLabel: latest.chartXLabel,
              chartYLabel: latest.chartYLabel,
              chartTitle: latest.chartTitle,
              chartDescription: latest.chartDescription,
              pythonCode: latest.pythonCode,
              pythonCodeSeaborn: latest.pythonCodeSeaborn,
              pythonKind: latest.pythonKind,
              presentationSpec: latest.presentationSpec,
            },
          ]
        : [];

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, [thread, pendingQuestion, agentBusy]);

  const pythonSnippets: PythonSnippet[] = chartPanels.flatMap((panel, index) => {
    if ((!panel.pythonCode && !panel.pythonCodeSeaborn) || !panel.pythonKind) return [];
    const shown =
      panelChartKinds[index] !== undefined && panel.compatibleCharts.includes(panelChartKinds[index]!)
        ? panelChartKinds[index]!
        : chartPanels.length === 1
          ? (chartKind ?? panel.chartKind)
          : panel.chartKind;
    return [
      {
        title: chartPanels.length > 1 ? (panel.chartTitle ?? "") : "",
        plotly: panel.pythonCode ?? null,
        seaborn: panel.pythonCodeSeaborn ?? null,
        spec: panel.presentationSpec ?? null,
        drawsKind: panel.pythonKind,
        shownKind: pickChartKind(panel, shown),
      },
    ];
  });
  // The Python tab only exists for results with code; fall back if the viewed turn has none.
  const activeTab: InspectorTab = inspectorTab === "python" && pythonSnippets.length === 0 ? "chart" : inspectorTab;
  const tabs: { id: InspectorTab; label: string }[] = [
    { id: "chart", label: "Chart" },
    { id: "table", label: "Data Table" },
    { id: "sql", label: "SQL Query" },
    ...(pythonSnippets.length > 0 ? [{ id: "python" as const, label: "Python" }] : []),
    { id: "method", label: "Methodology" },
  ];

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
    <div className="flex h-full min-h-0 flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
      <section className="flex min-h-[32rem] w-full min-w-0 flex-col lg:w-1/2 border-r border-[#e6e4eb] bg-[#f7f6fa]">
        <div className="border-b border-[#e6e4eb] bg-white px-5 py-3">
          <h2 className="text-[16px] font-semibold text-[#1c1a22]">
            Analysis chat
          </h2>
          <p className="text-[14px] text-[#6b6875]">
            Questions are answered with SQL you can inspect.
          </p>
        </div>

        <div
          ref={scrollRef}
          role="log"
          aria-live="polite"
          aria-label="Conversation"
          className="min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain px-4 py-4"
        >
          {thread.length === 0 && !pendingQuestion && (
            <div className="mx-auto mt-8 max-w-sm text-[14px] leading-relaxed text-[#55525e]">
              <p className="font-medium text-[#1c1a22]">Ask about this cohort.</p>
              <p className="mt-1">
                Pick a starter question below or type your own. Each answer shows its SQL
                and method on the right so you can check it.
              </p>
              <ol aria-label="Getting started" className="mt-5 grid grid-cols-3 items-start">
                {[
                  "Pick a cohort",
                  "Ask a question",
                  "Verify in the inspector",
                ].map((step, index) => (
                  <li key={step} className="relative flex min-w-0 flex-col items-center gap-1.5 text-center">
                    {index < 2 && <span aria-hidden="true" className="absolute left-1/2 top-3.5 h-px w-full bg-[#c9b8e6]" />}
                    <span aria-hidden="true" className="relative z-10 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#f1ecf8] text-[12px] font-semibold text-[#4e2a84] ring-1 ring-[#c9b8e6]">
                      {index + 1}
                    </span>
                    <span className="px-1 text-[13px] font-semibold leading-snug text-[#1c1a22]">
                      {step}
                    </span>
                  </li>
                ))}
              </ol>
            </div>
          )}

          {thread.map((msg) => (
            <ChatTurn
              key={msg.id}
              msg={msg}
              pinned={pins.some((p) => p.question === msg.question.trim())}
              onTogglePin={() => togglePin(msg.question)}
              active={msg.id === latest?.id}
              onSelect={() => {
                setSelectedId(msg.id === newest?.id ? null : msg.id);
                setInspectorTab("chart");
              }}
            />
          ))}

          {pendingQuestion && (
            <>
              <UserBubble text={pendingQuestion} />
              <AssistantLoadingBubble progress={agentProgress} />
            </>
          )}
        </div>

        <div className="border-t border-[#e6e4eb] bg-white p-3">
          {pins.length > 0 && (
            <div className="mb-2.5">
              <p className="mb-1 flex items-center gap-1 text-[12px] font-medium text-[#55525e]">
                <Pin className="h-3 w-3" aria-hidden /> Pinned
                {activeDataset?.remember !== true && (
                  <span className="font-normal text-[#6b6875]"> · this session only. Remember the dataset to keep them.</span>
                )}
              </p>
              <div className="flex flex-wrap gap-1.5">
                {pins.map((pin) => (
                  <span key={pin.id} className="inline-flex max-w-full items-center rounded-md border border-[#c9b8e6] bg-[#f4f0fa]">
                    <button
                      type="button"
                      disabled={agentBusy}
                      onClick={() => onSubmit(pin.question)}
                      title={pin.question}
                      className="min-w-0 truncate px-2.5 py-1.5 text-left text-[13px] text-[#3b1f66] hover:underline disabled:opacity-50"
                    >
                      {pin.question}
                    </button>
                    <button
                      type="button"
                      onClick={() => togglePin(pin.question)}
                      aria-label={`Unpin: ${pin.question}`}
                      className="shrink-0 rounded-r-md px-1.5 py-1.5 text-[#6b6875] hover:text-[#1c1a22]"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden />
                    </button>
                  </span>
                ))}
              </div>
            </div>
          )}
          <div className="mb-2.5 flex flex-wrap gap-1.5">
            {suggestions.map((p) => (
              <button
                key={p}
                type="button"
                disabled={agentBusy}
                onClick={() => onSubmit(p)}
                className="rounded-md border border-[#e6e4eb] bg-white px-3 py-1.5 text-left text-[13px] text-[#3d3a45] hover:border-[#4e2a84] disabled:opacity-50"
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
              name="question"
              autoComplete="off"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask a question  ( / )"
              aria-label="Ask a question"
              disabled={agentBusy}
              className="placeholder:text-[#6b6875] h-10 flex-1 rounded-lg border border-[#d4d0dd] px-3 text-[14px] focus:border-[#4e2a84] disabled:bg-[#f7f6fa]"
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

      <section className="flex min-h-[36rem] w-full min-w-0 flex-col bg-white lg:w-1/2">
        <div className="flex items-center justify-between border-b border-[#e6e4eb] px-4 py-2">
          <h2 className="text-[14px] font-semibold text-[#1c1a22]">
            Verification inspector
          </h2>
          {latest && (
            <div className="flex flex-wrap items-center justify-end gap-2">
              {chartPanels.length > 0 && (
                <div className="flex gap-0.5 rounded-lg bg-[#f1ecf8] p-0.5" role="group" aria-label="Chart renderer">
                  {([
                    ["echarts", "ECharts"],
                    ["plotly", "Plotly"],
                  ] as const).map(([engine, label]) => (
                    <button
                      key={engine}
                      type="button"
                      aria-pressed={chartEngine === engine}
                      onClick={() => setChartEngine(engine)}
                      className={`rounded-md px-2.5 py-1 text-[12px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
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
              {chartPanels.length === 1 && chartPanels[0]!.compatibleCharts.length > 0 && (
                <div className="flex flex-wrap gap-1" role="group" aria-label="Chart type">
                  {chartPanels[0]!.compatibleCharts.map((k) => (
                    <button
                      key={k}
                      type="button"
                      aria-pressed={
                        pickChartKind(chartPanels[0]!, chartKind ?? chartPanels[0]!.chartKind) === k
                      }
                      onClick={() => setChartKind(k)}
                      className={`rounded-md border px-2.5 py-1 text-[12px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
                        pickChartKind(chartPanels[0]!, chartKind ?? chartPanels[0]!.chartKind) === k
                          ? "border-[#4e2a84] bg-[#4e2a84] text-white"
                          : "border-[#e6e4eb] text-[#3d3a45] hover:border-[#c9b8e6]"
                      }`}
                    >
                      {CHART_LABELS[k]}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {viewingEarlier && latest && (
          <div className="flex items-center justify-between gap-3 border-b border-[#e6e4eb] bg-[#f1ecf8] px-4 py-2 text-[12px] text-[#4e2a84]">
            <span className="min-w-0 truncate">
              Viewing earlier answer: “{latest.question}”
            </span>
            <button
              type="button"
              onClick={() => setSelectedId(null)}
              className="shrink-0 font-medium underline underline-offset-2"
            >
              Back to latest
            </button>
          </div>
        )}

        <div
          className="flex border-b border-[#e6e4eb]"
          role="tablist"
          aria-label="Verification inspector"
          onKeyDown={(event) => {
            const index = tabs.findIndex((tab) => tab.id === activeTab);
            let nextIndex: number | null = null;
            if (event.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
            else if (event.key === "ArrowLeft") nextIndex = (index - 1 + tabs.length) % tabs.length;
            else if (event.key === "Home") nextIndex = 0;
            else if (event.key === "End") nextIndex = tabs.length - 1;
            if (nextIndex !== null) {
              event.preventDefault();
              const next = tabs[nextIndex]!;
              setInspectorTab(next.id);
              document.getElementById(`inspector-tab-${next.id}`)?.focus();
            }
          }}
        >
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              id={`inspector-tab-${t.id}`}
              aria-controls="inspector-tabpanel"
              aria-selected={activeTab === t.id}
              tabIndex={activeTab === t.id ? 0 : -1}
              onClick={() => setInspectorTab(t.id)}
              className={`px-4 py-2.5 text-[13px] ${
                activeTab === t.id
                  ? "font-semibold text-[#4e2a84] shadow-[inset_0_-2px_0_#4e2a84]"
                  : "text-[#6b6875] hover:text-[#1c1a22]"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        <div
          id="inspector-tabpanel"
          role="tabpanel"
          aria-labelledby={`inspector-tab-${activeTab}`}
          tabIndex={0}
          className={`min-h-0 flex-1 p-4 ${
            activeTab === "chart"
              ? "flex flex-col overflow-hidden"
              : "overflow-auto"
          }`}
        >
          {!latest ? (
            <p className="text-[14px] text-[#6b6875]">
              Run an analysis to inspect charts, SQL, and methodology.
            </p>
          ) : activeTab === "chart" ? (
            <div className="flex min-h-0 flex-1 items-stretch justify-center">
              {chartPanels.length > 0 && latest.chartData.length > 0 ? (
                <div
                  className={
                    chartPanels.length > 1
                      ? "flex max-h-full w-full flex-1 flex-col gap-6 overflow-y-auto"
                      : "flex w-full flex-1 flex-col"
                  }
                >
                  {chartPanels.map((panel, index) => {
                    const selectedForPanel =
                      panelChartKinds[index] !== undefined &&
                      panel.compatibleCharts.includes(panelChartKinds[index]!)
                        ? panelChartKinds[index]!
                        : chartPanels.length === 1
                          ? (chartKind ?? panel.chartKind)
                          : panel.chartKind;
                    const effectiveChart = pickChartKind(
                      panel,
                      selectedForPanel,
                    );
                    const slice: AnalysisResult = {
                      ...latest,
                      chartKind: panel.chartKind,
                      compatibleCharts: panel.compatibleCharts,
                      chartXKey: panel.chartXKey,
                      chartYKey: panel.chartYKey,
                      chartSeriesKey: panel.chartSeriesKey,
                      chartLowerKey: panel.chartLowerKey,
                      chartUpperKey: panel.chartUpperKey,
                      chartReferenceValue: panel.chartReferenceValue,
                      chartLogScale: panel.chartLogScale,
                      chartXLabel: panel.chartXLabel,
                      chartYLabel: panel.chartYLabel,
                      chartTitle: panel.chartTitle,
                      chartDescription: panel.chartDescription,
                    };
                    return (
                      <div
                        key={`${panel.chartTitle ?? "chart"}-${index}`}
                        className={
                          chartPanels.length > 1
                            ? "flex min-h-[360px] shrink-0 flex-col gap-2"
                            : "flex min-h-0 flex-1 flex-col gap-2"
                        }
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          {chartPanels.length > 1 && panel.chartTitle && (
                            <p className="text-[12px] font-medium text-[#3d3a45]">
                              {panel.chartTitle}
                            </p>
                          )}
                          {chartPanels.length > 1 &&
                            panel.compatibleCharts.length > 0 && (
                              <div
                                className="flex flex-wrap gap-1"
                                role="group"
                                aria-label={`Chart type panel ${index + 1}`}
                              >
                                {panel.compatibleCharts.map((k) => (
                                  <button
                                    key={k}
                                    type="button"
                                    aria-pressed={selectedForPanel === k}
                                    onClick={() =>
                                      setPanelChartKinds((prev) => ({
                                        ...prev,
                                        [index]: k,
                                      }))
                                    }
                                    className={`rounded-md border px-2.5 py-1 text-[12px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
                        selectedForPanel === k
                          ? "border-[#4e2a84] bg-[#4e2a84] text-white"
                          : "border-[#e6e4eb] text-[#3d3a45] hover:border-[#c9b8e6]"
                      }`}
                                  >
                                    {CHART_LABELS[k]}
                                  </button>
                                ))}
                              </div>
                            )}
                        </div>
                        <div
                          className={
                            chartPanels.length > 1
                              ? "flex min-h-[320px] flex-1 items-center justify-center"
                              : "flex min-h-[380px] flex-1 items-stretch justify-center"
                          }
                        >
                          <div
                            className={
                              chartPanels.length > 1
                                ? "mx-auto h-[320px] w-full max-w-4xl"
                                : "mx-auto h-full min-h-[380px] w-full max-w-4xl"
                            }
                          >
                            <AnalysisChart
                              result={slice}
                              chartKind={effectiveChart}
                              engine={chartEngine}
                            />
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <p className="rounded-lg border border-dashed border-[#d4d0dd] bg-[#f7f6fa] p-6 text-center text-[13px] text-[#55525e]">
                  This answer has no chart-ready data. Open the Data Table or SQL
                  Query tab.
                </p>
              )}
            </div>
          ) : activeTab === "table" ? (
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-3">
                <span className="text-[13px] tabular-nums text-[#6b6875]">
                  {latest.tableRows.length} {latest.tableRows.length === 1 ? "row" : "rows"}
                </span>
                {latest.tableRows.length > 0 && (
                  <button
                    type="button"
                    onClick={() => downloadTextFile("securequery_result.csv", resultToCsv(latest))}
                    className="rounded-lg border border-[#d4d0dd] bg-white px-3 py-1.5 text-[13px] font-semibold text-[#3d3a45] hover:border-[#4e2a84]"
                  >
                    Download CSV
                  </button>
                )}
              </div>
              <SummaryTable result={latest} />
            </div>
          ) : activeTab === "sql" ? (
            <SqlPanel
              sql={latest.sql}
              copied={copied}
              onOpenInSandbox={(text) => {
                stashSandboxDraft(text);
                setNav("sandbox");
              }}
              onCopy={async (text) => {
                try {
                  await navigator.clipboard.writeText(text);
                  setCopied(true);
                  window.setTimeout(() => setCopied(false), 1800);
                } catch {
                  setCopied(false);
                }
              }}
            />
          ) : activeTab === "python" ? (
            <PythonCodePanel
              key={`${activeDataset?.id}:${latest.id}`}
              snippets={pythonSnippets}
              datasetId={activeDataset?.id ?? null}
              sql={primarySqlFromResult(latest.sql)}
            />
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
      <div className="max-w-[min(85%,28rem)] rounded-lg bg-[#4e2a84] px-3.5 py-2.5 text-[14px] leading-relaxed text-white">
        {text}
      </div>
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
  onSelect,
  active,
  hasChart,
}: {
  children: ReactNode;
  label?: string;
  onSelect?: () => void;
  active?: boolean;
  hasChart?: boolean;
}) {
  return (
    <div className="flex justify-start">
      <div className="min-w-0 max-w-[min(94%,36rem)]">
        <div
          className={`rounded-lg border bg-white px-4 py-3 ${
            active ? "border-[#4e2a84] ring-1 ring-[#4e2a84]" : "border-[#e6e4eb]"
          }`}
        >
          {children}
          {onSelect && (
            <button
              type="button"
              onClick={onSelect}
              aria-pressed={active}
              className="mt-3 text-[12px] font-medium text-[#4e2a84] hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
            >
              {active
                ? "Showing in inspector"
                : hasChart
                  ? "View chart & details"
                  : "View details"}
            </button>
          )}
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
    : "Working on your question.";

  return (
    <div className="flex justify-start gap-2.5">
      <div
        className="space-y-3 rounded-lg border border-[#e6e4eb] bg-white px-4 py-3.5"
        role="status"
        aria-live="polite"
      >
        <p className="text-[14px] text-[#3d3a45]">{status}</p>
        <ol className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
          {PIPELINE_STEPS.map((step, stepIndex) => {
            const done = stepIndex < current;
            const active = stepIndex === current;
            return (
              <li key={step.id} className="flex items-center gap-1.5">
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
                    className={`flex h-5 w-5 items-center justify-center rounded-full text-[12px] ${
                      done
                        ? "bg-[#15803d] text-white"
                        : active
                          ? "animate-pulse bg-[#4e2a84] text-white"
                          : "bg-[#eeebf3] text-[#6b6875]"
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

const OFFLINE_SUFFIX = " (SQL agent unavailable, local deterministic parser used.)";

function ChatTurn({
  msg,
  active,
  pinned,
  onTogglePin,
  onSelect,
}: {
  msg: AnalysisResult;
  active: boolean;
  pinned: boolean;
  onTogglePin: () => void;
  onSelect: () => void;
}) {
  const offline = msg.interpretation.endsWith(OFFLINE_SUFFIX);
  const interpretation = offline
    ? msg.interpretation.slice(0, -OFFLINE_SUFFIX.length)
    : msg.interpretation;

  return (
    <div className="space-y-3">
      <UserBubble text={msg.question} />
      <div className="-mt-1 flex justify-end">
        <button
          type="button"
          aria-pressed={pinned}
          onClick={onTogglePin}
          className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[12px] text-[#6b6875] hover:text-[#4e2a84] focus-visible:outline-2 focus-visible:outline-[#4e2a84] aria-pressed:text-[#4e2a84]"
        >
          <Pin className={`h-3 w-3 ${pinned ? "fill-current" : ""}`} aria-hidden />
          {pinned ? "Pinned" : "Pin question"}
        </button>
      </div>
      <AssistantMessageRow
        onSelect={onSelect}
        active={active}
        hasChart={msg.chartData.length > 0}
      >
        <h3 className="mb-1.5 text-[15px] font-semibold leading-snug text-[#1c1a22]">
          {msg.headline}
        </h3>
        <p className="mb-3 text-[14px] leading-relaxed text-[#3d3a45]">
          {interpretation}
        </p>
        {offline && (
          <span className="mb-3 inline-block rounded-full bg-[#fef3c7] px-2.5 py-0.5 text-[12px] font-semibold text-[#92400e]">
            Offline mode · computed in your browser
          </span>
        )}
        <KpiStrip kpis={msg.kpis} />
      </AssistantMessageRow>
    </div>
  );
}

function resultToCsv(result: AnalysisResult): string {
  const esc = (value: unknown) => {
    const text = String(value ?? "");
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const lines = [result.tableColumns.map(esc).join(",")];
  for (const row of result.tableRows) {
    lines.push(result.tableColumns.map((c) => esc(row[c])).join(","));
  }
  return lines.join("\n");
}

function SummaryTable({ result }: { result: AnalysisResult }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-[#e6e4eb]">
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
            <tr key={rowIndex} className="border-t border-[#eeebf3] even:bg-[#f7f6fa]">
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
    <dl className="divide-y divide-[#eeebf3] rounded-lg border border-[#e6e4eb]">
      {rows.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[160px_1fr] gap-3 px-4 py-3 text-[14px]">
          <dt className="text-[#6b6875]">{k}</dt>
          <dd className="text-[#1c1a22]">{v}</dd>
        </div>
      ))}
    </dl>
  );
}


function SqlPanel({
  sql,
  copied,
  onCopy,
  onOpenInSandbox,
}: {
  sql: string;
  copied: boolean;
  onCopy: (text: string) => void;
  onOpenInSandbox: (text: string) => void;
}) {
  const codeTheme = useCodeTheme();
  const lines = useMemo(() => formatSql(sql), [sql]);
  const text = useMemo(() => sqlLinesToText(lines), [lines]);
  return (
    <div style={surfaceStyle(codeTheme)} className="overflow-hidden rounded-lg border border-[#e6e4eb]">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--code-border)] px-4 py-2">
        <span className="text-[12px] text-[var(--code-muted)]">
          Read-only SQL · {lines.filter((l) => l.tokens.length).length} lines
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <ThemePicker onSurface />
          {hasRealSql(sql) && (
            <button
              type="button"
              onClick={() => onOpenInSandbox(primarySqlFromResult(sql))}
              className="rounded-md bg-[#2a78d6] px-2.5 py-1 text-[12px] font-semibold text-white hover:bg-[#2468bd]"
            >
              Edit in sandbox
            </button>
          )}
          <button
            type="button"
            onClick={() => onCopy(text)}
            className="rounded-md bg-[var(--code-btn)] px-2.5 py-1 text-[12px] font-semibold text-[var(--code-fg)] hover:bg-[var(--code-btn-hover)]"
          >
            {copied ? "Copied" : "Copy SQL"}
          </button>
        </div>
      </div>
      <CodeBlock
        language="sql"
        code={text}
        ariaLabel="Formatted SQL"
        className="max-h-[560px]"
        numbered
      />
    </div>
  );
}
