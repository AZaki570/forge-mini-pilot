"use client";

import { classifyTurn, questionWithClarification, withoutNewMarker } from "@/lib/clarification";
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
import { parseCsvTextAsync, serializeDictionaryToCsv } from "@/lib/csv";
import { validateDictionaryAgainstColumns } from "@/lib/dataDictionary";
import { applyDescriptions, proposeDictionary } from "@/lib/dictionaryDetect";
import { readTable } from "@/lib/tableParse";
import { BROWSER_STORAGE_ALLOWED, purgeBrowserData } from "@/lib/storagePolicy";
import { syncDatasetToSqlAgent } from "@/lib/datasetAgentSync";
import { setSandboxRemount } from "@/lib/sandboxClient";
import type { AnalysisResult, Dataset, NavView, PrepIssue } from "@/lib/types";
import {
  agentUnavailableResult,
  querySqlAgentStream,
  type ConversationTurnPayload,
} from "@/lib/agentClient";
import { decideImport } from "@/lib/importFlow";
import {
  forgetDataset,
  loadRemembered,
  loadThread,
  saveActiveId,
  savePins,
  saveRememberedDataset,
  saveThread,
  type Pin,
} from "@/lib/persist";
import { mergeHydrated, replaceDataset } from "@/lib/rememberedMerge";

const SESSION_KEY = "securequery.session.v1";

interface SessionPayload {
  datasets: Dataset[];
  activeId: string | null;
}

function loadSession(): SessionPayload | null {
  if (typeof window === "undefined" || !BROWSER_STORAGE_ALLOWED) return null;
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

const SESSION_MAX_CELLS = 1_000_000;

function saveSession(datasets: Dataset[], activeId: string | null) {
  if (typeof window === "undefined" || !BROWSER_STORAGE_ALLOWED) return;
  // A very large cohort would block the tab to serialize and could not fit the storage quota anyway.
  const cells = datasets.reduce((n, d) => n + d.rows.length * d.columns.length, 0);
  if (cells > SESSION_MAX_CELLS) {
    try {
      sessionStorage.removeItem(SESSION_KEY);
    } catch {
      // ignore
    }
    return;
  }
  const payload: SessionPayload = { datasets, activeId };
  try {
    sessionStorage.setItem(SESSION_KEY, JSON.stringify(payload));
  } catch {
    // A large cohort can exceed the tab's storage quota; it simply won't survive a refresh.
  }
}

const MAX_HISTORY_CHARS = 12_000;

export function buildConversationHistory(
  priorThread: AnalysisResult[],
  excludeQuestion?: string,
): ConversationTurnPayload[] {
  const turns: ConversationTurnPayload[] = [];
  const hasSql = (msg: AnalysisResult) => {
    const text = msg.sql?.trim() ?? "";
    return text !== "" && text !== "-- query not run" && text !== "-- no sql returned";
  };
  const recent = priorThread.slice(-6);
  // General answers carry no SQL. Several in a row must not push the last query out of the history: a follow-up
  // such as "now only for women" still needs it.
  const lastWithSql = [...priorThread].reverse().find(hasSql);
  if (lastWithSql && !recent.includes(lastWithSql)) recent.unshift(lastWithSql);
  for (const msg of recent) {
    const q = msg.question.trim();
    if (!q) continue;
    if (excludeQuestion && q === excludeQuestion.trim()) continue;
    turns.push({ role: "user", content: q });
    const sql = msg.sql?.trim() ?? "";
    const sqlBlock =
      sql && sql !== "-- query not run" && sql !== "-- no sql returned"
        ? `\n\nSQL (verified when status succeeded):\n${sql.slice(0, 6_000)}${sql.length > 6_000 ? "\n…" : ""}`
        : "";
    const assistantBody = [
      `Headline: ${msg.headline}`,
      msg.interpretation ? `Summary: ${msg.interpretation}` : null,
      sqlBlock || null,
    ]
      .filter(Boolean)
      .join("\n");
    turns.push({
      role: "assistant",
      content: assistantBody.slice(0, MAX_HISTORY_CHARS),
    });
  }
  return turns;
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
  removeDataset: (id: string) => void;
  importDatasetPair: (input: {
    cohortText: string;
    cohortFileName: string;
    dictionaryText: string;
    dictionaryFileName: string;
    datasetId?: string;
    confirmIssues?: boolean;
    acceptedIssueIds?: string[];
    /** Dictionary column that lists the variable names, when it could not be found automatically. */
    dictionaryVariableColumn?: string;
    /** Dictionary columns the person chose to give the model. Suggested from header names when omitted. */
    dictionaryIncludeColumns?: string[];
    /** Descriptions the user wrote in the import dialog, by variable name. */
    dictionaryDescriptions?: Record<string, string>;
    /** Called with 0–1 while a large cohort file is being read. */
    onProgress?: (fraction: number) => void;
  }) => Promise<{
    warnings: string[];
    datasetId: string;
    confirmationRequired: boolean;
    issues: PrepIssue[];
    /** What the data dictionary leaves unsaid, to show beside the data checks. */
    dictionaryNotes: string[];
  }>;
  nav: NavView;
  setNav: (v: NavView) => void;
  search: string;
  setSearch: (q: string) => void;
  thread: AnalysisResult[];
  /** Keep (or stop keeping) a dataset, its history and its pins in this browser. */
  setRemember: (id: string, remember: boolean) => void;
  /** Pinned questions for the active dataset. */
  pins: Pin[];
  togglePin: (question: string) => void;
  /** Set when something could not be stored on this device. */
  storageNotice: string | null;
  dismissStorageNotice: () => void;
  agentBusy: boolean;
  agentProgress: { message: string; phase: string } | null;
  pendingQuestion: string | null;
  ask: (question: string, options?: { fresh?: boolean }) => Promise<void>;
  /** Cancels the analysis in flight; nothing is added to the conversation. */
  stopAsk: () => void;
  /** Mounts the active cohort on the SQL service if needed. Throws "DATA_REVIEW_REQUIRED" when fixes await review. */
  ensureAgentDataset: () => Promise<void>;
  importModalOpen: boolean;
  openImportModal: () => void;
  closeImportModal: () => void;
}

const NAV_IDS: NavView[] = ["workspace", "datasets", "insights", "dictionary", "sandbox", "patient", "faq"];
const NAV_KEY = "securequery.nav";

/** Active view lives in the URL hash so refresh, back/forward and shared links work. */
function navFromHash(): NavView {
  if (typeof window === "undefined") return "datasets";
  const hash = window.location.hash.slice(1) as NavView;
  if (NAV_IDS.includes(hash)) return hash;
  try {
    const last = window.localStorage.getItem(NAV_KEY) as NavView | null;
    if (last && NAV_IDS.includes(last)) return last;
  } catch {
    /* storage blocked: fall back to the default */
  }
  return "datasets";
}

const DatasetContext = createContext<DatasetContextValue | null>(null);

export function DatasetProvider({ children }: { children: ReactNode }) {
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [hydrated, setHydrated] = useState(false);
  const [nav, setNavState] = useState<NavView>(navFromHash);
  const setNav = useCallback((view: NavView) => {
    setNavState(view);
    try {
      window.localStorage.setItem(NAV_KEY, view);
    } catch {
      /* the last tab is a convenience only */
    }
    if (window.location.hash !== `#${view}`) {
      window.history.pushState(null, "", `#${view}`);
    }
  }, []);
  useEffect(() => {
    const sync = () => setNavState(navFromHash());
    window.addEventListener("popstate", sync);
    window.addEventListener("hashchange", sync);
    return () => {
      window.removeEventListener("popstate", sync);
      window.removeEventListener("hashchange", sync);
    };
  }, []);
  const [search, setSearch] = useState("");
  const [thread, setThread] = useState<AnalysisResult[]>([]);
  const [agentBusy, setAgentBusy] = useState(false);
  const [agentProgress, setAgentProgress] = useState<{ message: string; phase: string } | null>(null);
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [importModalOpen, setImportModalOpen] = useState(false);
  const lastSyncedId = useRef<string | null>(null);
  const askController = useRef<AbortController | null>(null);
  const [pinsById, setPinsById] = useState<Record<string, Pin[]>>({});
  const [storageNotice, setStorageNotice] = useState<string | null>(null);
  // Dataset objects already written to IndexedDB, so unchanged ones are not rewritten.
  const persisted = useRef(new Map<string, Dataset>());
  // The dataset whose saved thread is loaded into `thread`; guards against saving a stale thread.
  const threadOwner = useRef<string | null>(null);
  const datasetsRef = useRef<Dataset[]>([]);
  const pinsRef = useRef<Record<string, Pin[]>>({});
  useEffect(() => {
    datasetsRef.current = datasets;
    pinsRef.current = pinsById;
  }, [datasets, pinsById]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const session = loadSession();
      // Never blocks start-up for long: null means storage is unavailable, and the app runs session-only.
      purgeBrowserData();
      const remembered = BROWSER_STORAGE_ALLOWED ? await loadRemembered() : null;
      if (cancelled) return;
      const merged = mergeHydrated(session?.datasets ?? [], remembered?.datasets ?? []);
      for (const id of merged.staleRememberedIds) void forgetDataset(id);
      for (const d of merged.datasets) if (d.remember) persisted.current.set(d.id, d);
      setDatasets(merged.datasets);
      setPinsById(remembered?.pins ?? {});
      const wanted = session?.activeId ?? remembered?.activeId ?? null;
      setActiveId(merged.datasets.some((d) => d.id === wanted) ? wanted : (merged.datasets[0]?.id ?? null));
      setHydrated(true);
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Datasets the user did not choose to remember stay in this tab's session only.
  useEffect(() => {
    if (!hydrated) return;
    saveSession(
      datasets.filter((d) => !d.remember),
      activeId,
    );
  }, [datasets, activeId, hydrated]);

  useEffect(() => {
    if (!hydrated) return;
    void saveActiveId(activeId);
  }, [activeId, hydrated]);

  // Write remembered datasets (and their pins). A failed write turns the choice back off and says so.
  useEffect(() => {
    if (!hydrated) return;
    for (const d of datasets) {
      if (!d.remember || persisted.current.get(d.id) === d) continue;
      persisted.current.set(d.id, d);
      void saveRememberedDataset(d).then((ok) => {
        if (ok) {
          void savePins(d.id, pinsRef.current[d.id] ?? []);
          return;
        }
        if (persisted.current.get(d.id) !== d) return;
        persisted.current.delete(d.id);
        setDatasets((prev) => prev.map((x) => (x.id === d.id ? { ...x, remember: false } : x)));
        setStorageNotice(`Could not store "${d.name}" on this device, so it was not remembered. It stays available in this tab.`);
      });
    }
  }, [datasets, hydrated]);

  // Each dataset has its own conversation (selectDataset clears it); a remembered dataset gets its saved one back.
  useEffect(() => {
    if (!hydrated) return;
    let cancelled = false;
    threadOwner.current = null;
    if (!activeId) return;
    const id = activeId;
    if (!datasetsRef.current.find((d) => d.id === id)?.remember) {
      threadOwner.current = id;
      return;
    }
    void loadThread(id).then((saved) => {
      if (cancelled) return;
      if (saved) setThread((prev) => (prev.length ? prev : saved));
      threadOwner.current = id;
    });
    return () => {
      cancelled = true;
    };
  }, [activeId, hydrated]);

  const activeRemembered = datasets.find((d) => d.id === activeId)?.remember === true;
  useEffect(() => {
    if (!hydrated || !activeId || !activeRemembered || threadOwner.current !== activeId) return;
    const id = activeId;
    void saveThread(id, thread).then((ok) => {
      if (!ok) setStorageNotice("This conversation could not be stored on this device. It stays available in this tab.");
    });
  }, [thread, activeId, activeRemembered, hydrated]);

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
    // Re-importing the same file pair replaces the earlier copy instead of duplicating it,
    // and whatever was stored for the replaced copy is deleted so it cannot come back on reload.
    const { datasets: next, droppedIds } = replaceDataset(datasetsRef.current, dataset);
    for (const id of droppedIds) {
      if (id === dataset.id) continue;
      persisted.current.delete(id);
      void forgetDataset(id);
    }
    setDatasets(next);
    setActiveId(dataset.id);
    setThread([]);
  }, []);

  const selectDataset = useCallback((id: string) => {
    setActiveId(id);
    setThread([]);
  }, []);

  const setRemember = useCallback((id: string, remember: boolean) => {
    if (remember && !BROWSER_STORAGE_ALLOWED) return; // a build that keeps nothing in the browser never stores a dataset there
    if (!remember) {
      persisted.current.delete(id);
      void forgetDataset(id);
    }
    setDatasets((prev) => prev.map((d) => (d.id === id ? { ...d, remember } : d)));
  }, []);

  const togglePin = useCallback(
    (question: string) => {
      const q = question.trim();
      if (!activeId || !q) return;
      const id = activeId;
      const current = pinsRef.current[id] ?? [];
      const existing = current.find((p) => p.question === q);
      const next = existing
        ? current.filter((p) => p !== existing)
        : [...current, { id: `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`, question: q }].slice(-12);
      const map = { ...pinsRef.current, [id]: next };
      pinsRef.current = map;
      setPinsById(map);
      if (datasetsRef.current.find((d) => d.id === id)?.remember) void savePins(id, next);
    },
    [activeId],
  );

  const removeDataset = useCallback(
    (id: string) => {
      persisted.current.delete(id);
      void forgetDataset(id);
      const next = datasets.filter((d) => d.id !== id);
      setDatasets(next);
      if (activeId === id) {
        setActiveId(next[next.length - 1]?.id ?? null);
        setThread([]);
      }
    },
    [datasets, activeId],
  );

  const importDatasetPair = useCallback(
    async (input: {
      cohortText: string;
      cohortFileName: string;
      dictionaryText: string;
      dictionaryFileName: string;
      datasetId?: string;
      confirmIssues?: boolean;
      acceptedIssueIds?: string[];
      dictionaryVariableColumn?: string;
      dictionaryIncludeColumns?: string[];
      dictionaryDescriptions?: Record<string, string>;
      onProgress?: (fraction: number) => void;
    }) => {
      const parsed = await parseCsvTextAsync(input.cohortText, input.cohortFileName, input.onProgress);
      const datasetId = input.datasetId ?? parsed.id;
      // The dictionary may use any layout: its structure is detected here and sent on in one standard form.
      let dictionaryTable = null;
      try {
        dictionaryTable = input.dictionaryText.trim() ? readTable(input.dictionaryText) : null;
      } catch {
        dictionaryTable = null;
      }
      const dictionaryProposal = proposeDictionary(
        dictionaryTable,
        parsed.columns.map((c) => c.name),
        Object.fromEntries(parsed.columns.map((c) => [c.name, c.kind])),
        { variableColumn: input.dictionaryVariableColumn, includeColumns: input.dictionaryIncludeColumns },
      );
      const dictionary = applyDescriptions(
        dictionaryProposal.entries,
        input.dictionaryDescriptions ?? {},
        Object.fromEntries(parsed.columns.map((c) => [c.name, c.kind])),
      );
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
      const response = await syncDatasetToSqlAgent(dataset, {
        cohortCsv: input.cohortText,
        dictionaryCsv: serializeDictionaryToCsv(dataset),
      }, {
        confirmIssues: input.confirmIssues,
        acceptedIssueIds: input.acceptedIssueIds,
      });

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
      // Flagged values must be reviewed by the clinician before the dataset can be queried.
      // Clean data mounts straight away.
      const decision = decideImport(response);
      if (!decision.mount) {
        return { warnings, datasetId, confirmationRequired: true, issues: decision.issues, dictionaryNotes: decision.notes };
      }

      const confirmedDataset = applyConfirmedIssues(
        dataset,
        decision.issues,
        input.acceptedIssueIds ?? [],
      );
      const mountedDataset = { ...confirmedDataset, prepReviewed: true };
      mountDataset(mountedDataset);
      lastSyncedId.current = datasetId;
      return { warnings, datasetId, confirmationRequired: false, issues: decision.issues, dictionaryNotes: decision.notes };
    },
    [mountDataset],
  );

  const ensureAgentDataset = useCallback(async () => {
    if (!activeDataset) throw new Error("No dataset is loaded");
    if (lastSyncedId.current === activeDataset.id) return;
    const response = await syncDatasetToSqlAgent(activeDataset);
    if (response.confirmation_required) throw new Error("DATA_REVIEW_REQUIRED");
    lastSyncedId.current = activeDataset.id;
  }, [activeDataset]);

  // The server forgets mounted datasets when it restarts: the sandbox calls mount the active one again and retry.
  useEffect(() => {
    if (!activeDataset) return;
    setSandboxRemount(async () => {
      lastSyncedId.current = null;
      const response = await syncDatasetToSqlAgent(activeDataset);
      if (response.confirmation_required) throw new Error("DATA_REVIEW_REQUIRED");
      lastSyncedId.current = activeDataset.id;
    });
    return () => setSandboxRemount(null);
  }, [activeDataset]);

  const ask = useCallback(
    async (question: string, options: { fresh?: boolean } = {}) => {
      const trimmed = question.trim();
      if (!trimmed || !activeDataset) return;

      setAgentBusy(true);

      setAgentProgress(null);
      setPendingQuestion(trimmed);
      const controller = new AbortController();
      askController.current = controller;
      try {
        // Check the agent first so an offline server doesn't leave the chat waiting
        // before the no-answer card is shown.
        const agentReachable = await fetch("/api/agent/health", { cache: "no-store", signal: controller.signal })
          .then((res) => (res.ok ? res.json() : null))
          .then((data: { reachable?: boolean } | null) => Boolean(data?.reachable))
          .catch(() => false);
        if (controller.signal.aborted) return;
        if (!agentReachable) throw new Error("AGENT_OFFLINE");
        await ensureAgentDataset();
        if (controller.signal.aborted) return;
        // A new question starts clean: no earlier turns, and no pairing with a clarification it does not answer.
        const kind = classifyTurn(thread, trimmed);
        const isNew = kind === "new";
        const history = isNew ? [] : buildConversationHistory(thread, trimmed);
        // An answer to a clarification goes with the original question and what was asked (see lib/clarification.ts).
        const sent = isNew ? withoutNewMarker(trimmed) : questionWithClarification(thread, trimmed);
        const run = () =>
          querySqlAgentStream(
            activeDataset.id,
            sent,
            (message, phase) => setAgentProgress({ message, phase }),
            history,
            { signal: controller.signal, fresh: options.fresh },
          );
        let result;
        try {
          result = await run();
        } catch (err) {
          // The backend forgets datasets when it restarts: send it again and retry once.
          if (controller.signal.aborted || !(err instanceof Error && err.message.includes("not mounted"))) throw err;
          const response = await syncDatasetToSqlAgent(activeDataset);
          if (response.confirmation_required) throw new Error("DATA_REVIEW_REQUIRED");
          lastSyncedId.current = activeDataset.id;
          result = await run();
        }
        if (controller.signal.aborted) return;
        setThread((prev) => [...prev, sent === trimmed || isNew ? result : { ...result, question: trimmed }]);
      } catch (err) {
        // A stopped analysis leaves no answer behind and does not fall back to the offline parser.
        if (controller.signal.aborted) return;
        if (err instanceof Error && err.message === "DATA_REVIEW_REQUIRED") {
          setThread((prev) => [...prev, dataReviewRequiredResult(trimmed)]);
        } else {
          // Never show an unchecked local calculation in place of a checked answer.
          setThread((prev) => [...prev, agentUnavailableResult(trimmed)]);
        }
      } finally {
        if (askController.current === controller) askController.current = null;
        setAgentBusy(false);
        setAgentProgress(null);
        setPendingQuestion(null);
      }
    },
    [activeDataset, thread, ensureAgentDataset],
  );

  const stopAsk = useCallback(() => askController.current?.abort(), []);

  const value: DatasetContextValue = {
    datasets,
    activeId,
    activeDataset,
    setActiveId: selectDataset,
    mountDataset,
    removeDataset,
    importDatasetPair,
    nav,
    setNav,
    search,
    setSearch,
    thread,
    setRemember,
    pins: (activeId && pinsById[activeId]) || [],
    togglePin,
    storageNotice,
    dismissStorageNotice: () => setStorageNotice(null),
    agentBusy,
    agentProgress,
    pendingQuestion,
    ask,
    stopAsk,
    ensureAgentDataset,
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
