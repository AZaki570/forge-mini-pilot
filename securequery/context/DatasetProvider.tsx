"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { parseCsvText } from "@/lib/csv";
import {
  parseDataDictionaryCsv,
  validateDictionaryAgainstColumns,
} from "@/lib/dataDictionary";
import { syncDatasetToSqlAgent } from "@/lib/datasetAgentSync";
import { decideImport } from "@/lib/importFlow";
import type { AnalysisResult, Dataset, NavView, PrepIssue } from "@/lib/types";
import { agentUnavailableResult, querySqlAgentStream } from "@/lib/agentClient";

const SESSION_KEY = "securequery.session.v1";

interface SessionPayload {
  datasets: Dataset[];
  activeId: string | null;
}

function loadSession(): SessionPayload | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as SessionPayload;
    const datasets = (parsed.datasets ?? []).filter(
      (d) =>
        Array.isArray(d.rows) &&
        Array.isArray(d.columns) &&
        Array.isArray(d.dictionary),
    );
    if (!datasets.length) return null;
    return {
      datasets,
      activeId: parsed.activeId ?? datasets[0]!.id,
    };
  } catch {
    return null;
  }
}

function saveSession(datasets: Dataset[], activeId: string | null) {
  if (typeof window === "undefined") return;
  const payload: SessionPayload = { datasets, activeId };
  sessionStorage.setItem(SESSION_KEY, JSON.stringify(payload));
}

function applyConfirmedIssues(
  dataset: Dataset,
  issues: PrepIssue[],
  acceptedIssueIds: string[],
): Dataset {
  const accepted = new Set(acceptedIssueIds);
  if (accepted.size === 0) return dataset;
  const rows = dataset.rows.map((row) => {
    const updated = { ...row };
    for (const issue of issues) {
      if (!accepted.has(issue.id) || !(issue.column in updated)) continue;
      const value = updated[issue.column];
      if (issue.action === "rename") {
        if (String(value) === String(issue.detail.from)) {
          updated[issue.column] = String(issue.detail.to ?? "");
        }
        continue;
      }

      const listedValues = Array.isArray(issue.detail.values) ? issue.detail.values : [];
      const isListed = listedValues.some(
        (candidate) => candidate === value || String(candidate) === String(value),
      );
      const outside = Array.isArray(issue.detail.outside) ? issue.detail.outside : null;
      if (isListed) {
        updated[issue.column] = "";
      } else if (outside && value !== "") {
        const numeric = Number(value);
        const [low, high] = outside.map(Number);
        const sentinels = Array.isArray(issue.detail.sentinels)
          ? issue.detail.sentinels.map(Number)
          : [];
        if (
          Number.isFinite(numeric) &&
          !sentinels.includes(numeric) &&
          (numeric < low! || numeric > high!)
        ) {
          updated[issue.column] = "";
        }
      }
    }
    return updated;
  });
  return { ...dataset, rows };
}

function dataReviewRequiredResult(question: string): AnalysisResult {
  return {
    id: `review-${Date.now()}`,
    question,
    headline: "Review data checks before querying",
    interpretation:
      "This dataset has suggested fixes that need your review. Re-import it to review the checks; no SQL query was run.",
    kpis: [
      { label: "Status", value: "not run", sub: "data review required" },
      { label: "Rows", value: "—" },
      { label: "Tables", value: "—" },
      { label: "Answer", value: "—" },
    ],
    chartKind: "BAR",
    compatibleCharts: [],
    chartData: [],
    chartXKey: "x",
    chartYKey: "y",
    tableColumns: [],
    tableRows: [],
    sql: "-- query not run",
    methodology: {
      testName: "Data review required",
      testStatistic: "—",
      degreesOfFreedom: "—",
      variableRoles: "Resolve the flagged data checks before analysis.",
    },
  };
}

interface DatasetContextValue {
  datasets: Dataset[];
  activeId: string | null;
  activeDataset: Dataset | null;
  setActiveId: (id: string) => void;
  mountDataset: (dataset: Dataset) => void;
  importDatasetPair: (input: {
    cohortText: string;
    cohortFileName: string;
    dictionaryText: string;
    dictionaryFileName: string;
    datasetId?: string;
    confirmIssues?: boolean;
    acceptedIssueIds?: string[];
  }) => Promise<{
    warnings: string[];
    datasetId: string;
    confirmationRequired: boolean;
    issues: PrepIssue[];
  }>;
  nav: NavView;
  setNav: (v: NavView) => void;
  search: string;
  setSearch: (q: string) => void;
  thread: AnalysisResult[];
  agentBusy: boolean;
  pendingQuestion: string | null;
  agentProgress: { message: string; phase: string } | null;
  ask: (question: string) => Promise<void>;
  importModalOpen: boolean;
  openImportModal: () => void;
  closeImportModal: () => void;
}

const DatasetContext = createContext<DatasetContextValue | null>(null);

export function DatasetProvider({ children }: { children: ReactNode }) {
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [hydrated, setHydrated] = useState(false);
  const [nav, setNav] = useState<NavView>("datasets");
  const [search, setSearch] = useState("");
  const [thread, setThread] = useState<AnalysisResult[]>([]);
  const [agentBusy, setAgentBusy] = useState(false);
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [agentProgress, setAgentProgress] = useState<{ message: string; phase: string } | null>(null);
  const [importModalOpen, setImportModalOpen] = useState(false);
  const lastSyncedId = useRef<string | null>(null);

  useEffect(() => {
    const saved = loadSession();
    if (saved?.datasets.length) {
      setDatasets(saved.datasets);
      setActiveId(saved.activeId ?? saved.datasets[0]!.id);
    }
    setHydrated(true);
  }, []);

  useEffect(() => {
    if (!hydrated) return;
    saveSession(datasets, activeId);
  }, [datasets, activeId, hydrated]);

  const activeDataset = useMemo(
    () => datasets.find((d) => d.id === activeId) ?? null,
    [datasets, activeId],
  );

  useEffect(() => {
    if (!hydrated || !activeDataset) return;
    if (lastSyncedId.current === activeDataset.id) return;

    let cancelled = false;
    void syncDatasetToSqlAgent(activeDataset)
      .then((response) => {
        if (!cancelled && !response.confirmation_required) {
          lastSyncedId.current = activeDataset.id;
        }
      })
      .catch((err) => {
        console.warn("SQL agent dataset sync failed:", err);
      });

    return () => {
      cancelled = true;
    };
  }, [hydrated, activeDataset]);

  const mountDataset = useCallback((dataset: Dataset) => {
    setDatasets((prev) => {
      if (prev.some((d) => d.id === dataset.id)) {
        return prev.map((d) => (d.id === dataset.id ? dataset : d));
      }
      return [...prev, dataset];
    });
    setActiveId(dataset.id);
    setThread([]);
  }, []);

  const importDatasetPair = useCallback(
    async (input: {
      cohortText: string;
      cohortFileName: string;
      dictionaryText: string;
      dictionaryFileName: string;
      datasetId?: string;
      confirmIssues?: boolean;
      acceptedIssueIds?: string[];
    }) => {
      const parsed = parseCsvText(input.cohortText, input.cohortFileName);
      const datasetId = input.datasetId ?? parsed.id;
      const dictionary = parseDataDictionaryCsv(input.dictionaryText);
      const { missingInDictionary, extraInDictionary } =
        validateDictionaryAgainstColumns(
          dictionary,
          parsed.columns.map((c) => c.name),
        );

      const dataset: Dataset = {
        ...parsed,
        id: datasetId,
        dictionary,
        dictionaryFileName: input.dictionaryFileName,
        mountedAt: new Date().toISOString(),
      };
      // Wait for the backend's data checks: flagged values must be reviewed by the
      // clinician before the dataset can be queried. Clean data mounts straight away.
      const response = await syncDatasetToSqlAgent(dataset, {
        cohortCsv: input.cohortText,
        dictionaryCsv: input.dictionaryText,
      }, {
        confirmIssues: input.confirmIssues,
        acceptedIssueIds: input.acceptedIssueIds,
      });
      const decision = decideImport(response);

      const warnings: string[] = [];
      if (missingInDictionary.length) {
        warnings.push(
          `Dictionary missing ${missingInDictionary.length} cohort column(s): ${missingInDictionary.join(", ")}`,
        );
      }
      if (extraInDictionary.length) {
        warnings.push(
          `Dictionary has ${extraInDictionary.length} extra variable(s) not in cohort: ${extraInDictionary.join(", ")}`,
        );
      }
      if (!decision.mount) {
        return { warnings, datasetId, confirmationRequired: true, issues: decision.issues };
      }
      const confirmedDataset = applyConfirmedIssues(
        dataset,
        decision.issues,
        input.acceptedIssueIds ?? [],
      );
      mountDataset({ ...confirmedDataset, prepReviewed: true });
      lastSyncedId.current = datasetId;
      return { warnings, datasetId, confirmationRequired: false, issues: decision.issues };
    },
    [mountDataset],
  );

  const ask = useCallback(
    async (question: string) => {
      const trimmed = question.trim();
      if (!trimmed || !activeDataset) return;

      setAgentBusy(true);
      setPendingQuestion(trimmed);
      setAgentProgress(null);
      try {
        // Check the agent first (3 second limit) so an offline server
        // doesn't leave the chat waiting before the no-answer card is shown.
        const agentReachable = await fetch("/api/agent/health", { cache: "no-store" })
          .then((res) => (res.ok ? res.json() : null))
          .then((data: { reachable?: boolean } | null) => Boolean(data?.reachable))
          .catch(() => false);
        if (!agentReachable) throw new Error("AGENT_OFFLINE");
        if (lastSyncedId.current !== activeDataset.id) {
          const response = await syncDatasetToSqlAgent(activeDataset);
          if (!response.confirmation_required) {
            lastSyncedId.current = activeDataset.id;
          }
        }
        const onProgress = (message: string, phase: string) => {
          setAgentProgress({ message, phase });
        };
        let result;
        try {
          result = await querySqlAgentStream(activeDataset.id, trimmed, onProgress);
        } catch (err) {
          // The backend forgets datasets when it restarts: send it again and retry once.
          if (!(err instanceof Error && err.message.includes("not mounted"))) throw err;
          const response = await syncDatasetToSqlAgent(activeDataset);
          if (response.confirmation_required) throw new Error("DATA_REVIEW_REQUIRED");
          lastSyncedId.current = activeDataset.id;
          result = await querySqlAgentStream(activeDataset.id, trimmed, onProgress);
        }
        setThread((prev) => [...prev, result]);
      } catch (err) {
        if (err instanceof Error && err.message === "DATA_REVIEW_REQUIRED") {
          setThread((prev) => [...prev, dataReviewRequiredResult(trimmed)]);
        } else {
          // Never show an unchecked local calculation in place of a checked answer.
          setThread((prev) => [...prev, agentUnavailableResult(trimmed)]);
        }
      } finally {
        setAgentBusy(false);
        setPendingQuestion(null);
        setAgentProgress(null);
      }
    },
    [activeDataset],
  );

  const value: DatasetContextValue = {
    datasets,
    activeId,
    activeDataset,
    setActiveId,
    mountDataset,
    importDatasetPair,
    nav,
    setNav,
    search,
    setSearch,
    thread,
    agentBusy,
    pendingQuestion,
    agentProgress,
    ask,
    importModalOpen,
    openImportModal: () => setImportModalOpen(true),
    closeImportModal: () => setImportModalOpen(false),
  };

  if (!hydrated) {
    return (
      <div className="flex h-screen items-center justify-center bg-white text-[15px] text-[#6b7280]">
        Loading session…
      </div>
    );
  }

  return (
    <DatasetContext.Provider value={value}>{children}</DatasetContext.Provider>
  );
}

export function useDataset() {
  const ctx = useContext(DatasetContext);
  if (!ctx) throw new Error("useDataset must be used within DatasetProvider");
  return ctx;
}
