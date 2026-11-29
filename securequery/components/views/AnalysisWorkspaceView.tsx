"use client";

import { ReusedNote } from "@/components/ReusedNote";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useDataset } from "@/context/DatasetProvider";
import { InlineAnswer, SummaryTable } from "@/components/InlineAnswer";
import { AnalysisChart } from "@/components/AnalysisChart";
import { ChartTabs } from "@/components/ChartTabs";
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
import { ArrowDown } from "lucide-react";
import { ChatComposer } from "@/components/ChatComposer";
import { RichText } from "@/components/RichText";
import { AnswerActions } from "@/components/AnswerActions";
import { CannotVerifyCard, CheckedBadge, GeneralAnswerBadge, RateAnswer, UncheckedBadge } from "@/components/CrossCheckCards";
import { AnswerParts } from "@/components/AnswerParts";
import { HowComputed } from "@/components/HowComputed";
import { SummaryView } from "@/components/SummaryView";
import { chooseSummaryView } from "@/lib/summaryView";
import { canRate } from "@/lib/agentClient";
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
    stopAsk,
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
  // With several charts for one answer, one is shown at a time and the others sit behind tabs.
  const [panelTab, setPanelTab] = useState(0);
  const [chartEngine, setChartEngine] = useState<ChartEngine>("echarts");
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  // Follow new content only while the reader is at the bottom (like Claude and ChatGPT).
  const focusAfterEdit = useRef(false);
  const stuckRef = useRef(true);
  const [atBottom, setAtBottom] = useState(true);
  const [seenCount, setSeenCount] = useState(0);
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

  // A general answer (no SQL, nothing to verify) never takes over the inspector: it keeps showing the last answer
  // that has a query, and the thread keeps pointing at that one.
  const newest = [...thread].reverse().find((m) => !isGeneralAnswer(m)) ?? null;
  // A new checked answer snaps the inspector back to it (adjust state during render).
  if ((newest?.id ?? null) !== seenNewestId) {
    setSeenNewestId(newest?.id ?? null);
    setSelectedId(null);
  }
  // The answer shown in the inspector: a chosen earlier turn, else the newest one with a query.
  const latest =
    (selectedId && thread.find((m) => m.id === selectedId && !isGeneralAnswer(m))) || newest;
  const viewingEarlier = latest !== null && latest !== newest;
  const latestId = latest?.id ?? null;
  useEffect(() => setPanelTab(0), [latestId]);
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

  // Finished answers only: a pending question turning into its answer must still count as new content.
  const turnCount = thread.length;
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (thread.length === 0) stuckRef.current = true;
    if (stuckRef.current) el.scrollTop = el.scrollHeight;
  }, [thread, pendingQuestion, agentBusy]);

  const onLogScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    stuckRef.current = near;
    setAtBottom(near);
    if (near) setSeenCount(turnCount);
  };
  const jumpToLatest = () => {
    const el = scrollRef.current;
    if (!el) return;
    stuckRef.current = true;
    el.scrollTo({ top: el.scrollHeight, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  };
  const showJump = !atBottom && turnCount > seenCount;

  const tabbed = chartPanels.length > 1;
  const activePanel = Math.min(panelTab, Math.max(0, chartPanels.length - 1));
  const shownPanels = tabbed ? [activePanel] : chartPanels.map((_, i) => i);

  const pythonSnippets: PythonSnippet[] = chartPanels.flatMap((panel, index) => {
    // Code arrives with the answer, or (the usual case) is built by the server when the Python tab asks for it.
    const hasCode = Boolean(panel.pythonCode || panel.pythonCodeSeaborn) && Boolean(panel.pythonKind);
    if (!hasCode && !panel.presentationSpec) return [];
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
        drawsKind: hasCode ? panel.pythonKind! : null,
        shownKind: pickChartKind(panel, shown),
      },
    ];
  });
  // The Python tab only exists for results with code; fall back if the viewed turn has none.
  // A chart that only repeats the table is dropped when the answer arrives, so an answer may have none: then the
  // Chart tab is not offered and the table is what opens.
  const chartAvailable = chartPanels.length > 0 && (latest?.chartData.length ?? 0) > 0;
  // Without a model-chosen chart, a summary view drawn from the table takes the Chart tab's place.
  const summaryAvailable = !chartAvailable && !!latest && chooseSummaryView(latest.tableColumns, latest.tableRows) !== null;
  const chartTabShown = chartAvailable || summaryAvailable;
  const fallbackTab: InspectorTab = chartTabShown ? "chart" : "table";
  const activeTab: InspectorTab =
    (inspectorTab === "python" && pythonSnippets.length === 0) || (inspectorTab === "chart" && !chartTabShown)
      ? fallbackTab
      : inspectorTab;
  const tabs: { id: InspectorTab; label: string }[] = [
    ...(chartTabShown ? [{ id: "chart" as const, label: "Chart" }] : []),
    { id: "table", label: "Data Table" },
    { id: "sql", label: "SQL Query" },
    ...(pythonSnippets.length > 0 ? [{ id: "python" as const, label: "Python" }] : []),
    { id: "method", label: "Methodology" },
  ];

  const onSubmit = (q: string) => {
    const trimmed = q.trim();
    if (!trimmed || agentBusy) return;
    stuckRef.current = true;
    ask(trimmed);
    setInput("");
  };

  // Asking the same question again is a request for a new computation, not for the stored answer.
  const onRerun = (q: string) => {
    if (agentBusy) return;
    stuckRef.current = true;
    ask(q.trim(), { fresh: true });
  };

  // Stopping hands the question back, so nothing typed is lost.
  const onStop = () => {
    const question = pendingQuestion;
    stopAsk();
    if (question && !input.trim()) setInput(question);
    inputRef.current?.focus();
  };

  const editQuestion = (question: string) => {
    focusAfterEdit.current = true;
    setInput(question);
  };
  // Once the edited text is in the box, focus it with the caret at the end.
  useEffect(() => {
    if (!focusAfterEdit.current) return;
    focusAfterEdit.current = false;
    const el = inputRef.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, [input]);


  if (!activeDataset) {
    return (
      <NoDatasetPlaceholder title="Mount a cohort to run deterministic analyses" />
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col overflow-y-auto lg:flex-row lg:overflow-hidden">
      <section className="flex min-h-[32rem] w-full min-w-0 flex-col border-r border-[#e6e4eb] bg-[#fafafb] lg:w-1/2">
        <div className="border-b border-[#e6e4eb] bg-white px-5 py-3">
          <h2 className="text-[16px] font-semibold text-[#1c1a22]">
            Analysis chat
          </h2>
          <p className="text-[14px] text-[#6b6875]">
            Questions are answered with SQL you can inspect.
          </p>
        </div>

        <div className="relative flex min-h-0 flex-1 flex-col">
          <div
            ref={scrollRef}
            data-tour="conversation"
            onScroll={onLogScroll}
            role="log"
            aria-live="polite"
            aria-label="Conversation"
            className="max-h-[70vh] min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain px-4 py-4 lg:max-h-none"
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
              <ChatTurn
                key={msg.id}
                msg={msg}
                pinned={pins.some((p) => p.question === msg.question.trim())}
                busy={agentBusy}
                onTogglePin={() => togglePin(msg.question)}
                onRetry={() => onRerun(msg.question)}
                onEdit={() => editQuestion(msg.question)}
                onRephrase={editQuestion}
                active={msg.id === latest?.id}
                onSelect={
                  isGeneralAnswer(msg)
                    ? undefined
                    : () => {
                        setSelectedId(msg.id === newest?.id ? null : msg.id);
                        setInspectorTab("chart"); // falls back to the table when this answer has no chart
                      }
                }
              />
            ))}

            {pendingQuestion && (
              <>
                <UserBubble text={pendingQuestion} />
                <AssistantLoadingBubble progress={agentProgress} />
              </>
            )}
          </div>

          {showJump && (
            <button
              type="button"
              onClick={jumpToLatest}
              className="absolute bottom-3 left-1/2 inline-flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-[#d4d0dd] bg-white px-3 py-1.5 text-[13px] font-medium text-[#3d3a45] shadow-[0_2px_8px_rgba(28,26,34,0.12)] hover:border-[#4e2a84] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
            >
              <ArrowDown className="h-3.5 w-3.5" aria-hidden />
              Latest
            </button>
          )}
        </div>

        <ChatComposer
          value={input}
          onChange={setInput}
          onSubmit={onSubmit}
          busy={agentBusy}
          onStop={onStop}
          inputRef={inputRef}
          pins={pins}
          suggestions={thread.length === 0 && !pendingQuestion ? suggestions : []}
          onAsk={onSubmit}
          onUnpin={togglePin}
          pinsPersist={activeDataset?.remember === true}
        />
      </section>

      <section data-tour="inspector" className="flex min-h-[36rem] w-full min-w-0 flex-col bg-white lg:w-1/2">
        <div className="flex items-center justify-between border-b border-[#e6e4eb] px-4 py-2">
          <h2 className="text-[14px] font-semibold text-[#1c1a22]">
            Verification inspector
          </h2>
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
                <div className="flex w-full flex-1 flex-col gap-3">
                  {tabbed && (
                    <ChartTabs
                      titles={chartPanels.map((panel) => panel.chartTitle ?? "")}
                      active={activePanel}
                      onSelect={setPanelTab}
                    />
                  )}
                  <div
                    id="chart-tabpanel"
                    role={tabbed ? "tabpanel" : undefined}
                    aria-labelledby={tabbed ? `chart-tab-${activePanel}` : undefined}
                    className="flex w-full flex-1 flex-col"
                  >
                    {shownPanels.map((index) => {
                      const panel = chartPanels[index]!;
                      const selectedForPanel =
                        panelChartKinds[index] !== undefined &&
                        panel.compatibleCharts.includes(panelChartKinds[index]!)
                          ? panelChartKinds[index]!
                          : chartPanels.length === 1
                            ? (chartKind ?? panel.chartKind)
                            : panel.chartKind;
                      const effectiveChart = pickChartKind(panel, selectedForPanel);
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
                          className="flex min-h-0 flex-1 flex-col gap-3"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
                            {panel.compatibleCharts.length > 1 ? (
                              <div
                                className="flex flex-wrap gap-0.5 rounded-lg bg-[#f1ecf8] p-0.5"
                                role="group"
                                aria-label="Chart type"
                              >
                                {panel.compatibleCharts.map((k) => (
                                  <button
                                    key={k}
                                    type="button"
                                    aria-pressed={effectiveChart === k}
                                    onClick={() =>
                                      tabbed
                                        ? setPanelChartKinds((prev) => ({ ...prev, [index]: k }))
                                        : setChartKind(k)
                                    }
                                    className={`rounded-md px-2.5 py-1 text-[12px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
                                      effectiveChart === k
                                        ? "bg-white font-semibold text-[#4e2a84] shadow-[0_1px_2px_rgba(78,42,132,0.15)]"
                                        : "text-[#55525e] hover:text-[#1c1a22]"
                                    }`}
                                  >
                                    {CHART_LABELS[k]}
                                  </button>
                                ))}
                              </div>
                            ) : (
                              <span />
                            )}
                            <div className="flex items-center gap-1.5 text-[12px] text-[#6b6875]">
                              <span id="chart-renderer-label">Drawn with</span>
                              <div className="flex gap-0.5 rounded-lg bg-[#f1ecf8] p-0.5" role="group" aria-labelledby="chart-renderer-label">
                                {([
                                  ["echarts", "ECharts"],
                                  ["plotly", "Plotly"],
                                ] as const).map(([engine, label]) => (
                                  <button
                                    key={engine}
                                    type="button"
                                    aria-pressed={chartEngine === engine}
                                    onClick={() => setChartEngine(engine)}
                                    className={`rounded-md px-2.5 py-1 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
                                      chartEngine === engine
                                        ? "bg-white font-semibold text-[#4e2a84] shadow-[0_1px_2px_rgba(78,42,132,0.15)]"
                                        : "text-[#55525e] hover:text-[#1c1a22]"
                                    }`}
                                  >
                                    {label}
                                  </button>
                                ))}
                              </div>
                            </div>
                          </div>
                          <div className="flex min-h-[380px] flex-1 items-stretch justify-center">
                            <div className="mx-auto h-full min-h-[380px] w-full max-w-4xl">
                              <AnalysisChart result={slice} chartKind={effectiveChart} engine={chartEngine} />
                            </div>
                          </div>
                          {tabbed && panel.chartDescription && (
                            <p className="mx-auto w-full max-w-4xl text-[12.5px] leading-relaxed text-[#55525e]">
                              {panel.chartDescription}
                            </p>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : summaryAvailable ? (
                <div className="w-full max-w-4xl">
                  <SummaryView result={latest} large />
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
  footer,
  tourTarget,
}: {
  children: ReactNode;
  label?: string;
  onSelect?: () => void;
  active?: boolean;
  hasChart?: boolean;
  footer?: ReactNode;
  tourTarget?: string;
}) {
  return (
    <div className="flex justify-start">
      <div className="min-w-0 max-w-[min(94%,36rem)]">
        <div
          data-tour={tourTarget}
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
        {footer}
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
  const current = Math.min(pipelineStepIndex(phase), PIPELINE_STEPS.length - 1);
  const status = progress
    ? friendlyAgentStatus(progress.message, progress.phase)
    : "Working on your question.";

  return (
    <div className="flex justify-start">
      <div className="space-y-1 px-1 py-1" role="status" aria-live="polite">
        <div className="flex items-center gap-2.5">
          <TypingIndicator />
          <p className="text-[14px] text-[#3d3a45]">{status}</p>
        </div>
        <p className="pl-0.5 text-[12px] text-[#6b6875]">
          Step {current + 1} of {PIPELINE_STEPS.length} · {PIPELINE_STEPS[current]?.label}
        </p>
      </div>
    </div>
  );
}

const OFFLINE_SUFFIX = " (SQL agent unavailable, local deterministic parser used.)";

/** A general answer comes from the model alone: no SQL, no check, so there is nothing for the inspector to show. */
function isGeneralAnswer(msg: AnalysisResult): boolean {
  return msg.crossCheck?.category === "general_answer";
}

function ChatTurn({
  msg,
  active,
  pinned,
  busy,
  onTogglePin,
  onRetry,
  onEdit,
  onRephrase,
  onSelect,
}: {
  msg: AnalysisResult;
  active: boolean;
  pinned: boolean;
  busy: boolean;
  onTogglePin: () => void;
  onRetry: () => void;
  onEdit: () => void;
  onRephrase: (question: string) => void;
  onSelect?: () => void;
}) {
  const offline = msg.interpretation.endsWith(OFFLINE_SUFFIX);
  const interpretation = offline
    ? msg.interpretation.slice(0, -OFFLINE_SUFFIX.length)
    : msg.interpretation;
  // No model-chosen chart: the table gets a summary view instead (a heat-table replaces the plain table).
  const summary = msg.compatibleCharts.length === 0 ? chooseSummaryView(msg.tableColumns, msg.tableRows) : null;

  return (
    <div className="space-y-3">
      <UserBubble text={msg.question} />
      <AssistantMessageRow
        onSelect={onSelect}
        active={active}
        hasChart={msg.chartData.length > 0 && msg.compatibleCharts.length > 0}
        tourTarget={active ? "answer" : undefined}
        footer={
          <AnswerActions
            msg={msg}
            text={`${msg.headline}\n\n${interpretation}`}
            pinned={pinned}
            busy={busy}
            onRetry={onRetry}
            onEdit={onEdit}
            onTogglePin={onTogglePin}
          />
        }
      >
        {msg.crossCheck?.status === "disagreed" ? (
          <CannotVerifyCard msg={msg} onRephrase={onEdit} />
        ) : (
          <>
            {msg.crossCheck?.status === "agreed" ? <CheckedBadge /> : null}
            {msg.crossCheck?.category === "switched_off" ? <UncheckedBadge /> : null}
            {msg.crossCheck?.category === "general_answer" ? <GeneralAnswerBadge /> : null}
            <h3 className="mb-1.5 text-[15px] font-semibold leading-snug text-[#1c1a22]">
              {msg.headline}
            </h3>
            {msg.reused ? <ReusedNote reused={msg.reused} onRerun={onRetry} busy={busy} /> : null}
            {msg.crossCheck?.category === "general_answer" ? (
              <RichText text={interpretation} className="mb-3" />
            ) : (
              <p className="mb-3 whitespace-pre-line text-[14px] leading-relaxed text-[#3d3a45]">
                {interpretation}
              </p>
            )}
            {offline && (
              <span className="mb-3 inline-block rounded-full bg-[#fef3c7] px-2.5 py-0.5 text-[12px] font-semibold text-[#92400e]">
                Offline mode · computed in your browser
              </span>
            )}
            {summary?.kind === "heat" ? (
              <SummaryView result={msg} />
            ) : (
              <>
                <InlineAnswer result={msg} />
                {summary ? <SummaryView result={msg} /> : null}
              </>
            )}
            <HowComputed info={msg.howComputed} />
            <AssumptionsList items={msg.howComputed?.assumptions.length ? undefined : msg.assumptions} />
            <ResultMeta msg={msg} />
            {canRate(msg) ? <RateAnswer msg={msg} /> : null}
          </>
        )}
        <AnswerParts parts={msg.parts} onRephrase={onRephrase} />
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


function AssumptionsList({ items }: { items?: string[] }) {
  if (!items || items.length === 0) return null;
  return (
    <details className="mb-3 text-[13px] text-[#55525e]">
      <summary className="cursor-pointer font-medium text-[#4e2a84]">
        Assumptions ({items.length})
      </summary>
      <ul className="mt-1.5 list-disc space-y-1 pl-5">
        {items.map((item, index) => (
          <li key={index}>{item}</li>
        ))}
      </ul>
    </details>
  );
}

/** One quiet line under the answer: size of the result and the table it came from. */
function ResultMeta({ msg }: { msg: AnalysisResult }) {
  const rows = msg.tableRows.length;
  const table = msg.kpis[2]?.sub;
  const parts = [
    rows > 0 ? `${rows.toLocaleString("en-US")} ${rows === 1 ? "row" : "rows"}` : null,
    table && table !== "—" ? `from ${table}` : null,
    msg.kpis[1]?.sub === "truncated" ? "truncated" : null,
  ].filter(Boolean);
  if (parts.length === 0) return null;
  return <p className="border-t border-[#eeebf3] pt-2 text-[12px] text-[#6b6875]">{parts.join(" · ")}</p>;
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
