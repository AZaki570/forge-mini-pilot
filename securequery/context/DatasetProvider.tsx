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
import type { AnalysisResult, Dataset, NavView } from "@/lib/types";
import { querySqlAgentStream } from "@/lib/agentClient";
import { runDeterministicQuery } from "@/lib/queryEngine";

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
  }) => { warnings: string[] };
  nav: NavView;
  setNav: (v: NavView) => void;
  search: string;
  setSearch: (q: string) => void;
  thread: AnalysisResult[];
  agentBusy: boolean;
  pendingQuestion: string | null;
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
      .then(() => {
        if (!cancelled) lastSyncedId.current = activeDataset.id;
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
    (input: {
      cohortText: string;
      cohortFileName: string;
      dictionaryText: string;
      dictionaryFileName: string;
    }) => {
      const parsed = parseCsvText(input.cohortText, input.cohortFileName);
      const dictionary = parseDataDictionaryCsv(input.dictionaryText);
      const { missingInDictionary, extraInDictionary } =
        validateDictionaryAgainstColumns(
          dictionary,
          parsed.columns.map((c) => c.name),
        );

      const dataset: Dataset = {
        ...parsed,
        dictionary,
        dictionaryFileName: input.dictionaryFileName,
        mountedAt: new Date().toISOString(),
      };
      mountDataset(dataset);

      void syncDatasetToSqlAgent(dataset, {
        cohortCsv: input.cohortText,
        dictionaryCsv: input.dictionaryText,
      })
        .then(() => {
          lastSyncedId.current = dataset.id;
        })
        .catch((err) => {
          console.warn("SQL agent dataset sync failed:", err);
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
      return { warnings };
    },
    [mountDataset],
  );

  const ask = useCallback(
    async (question: string) => {
      const trimmed = question.trim();
      if (!trimmed || !activeDataset) return;

      setAgentBusy(true);
      setPendingQuestion(trimmed);
      try {
        if (lastSyncedId.current !== activeDataset.id) {
          await syncDatasetToSqlAgent(activeDataset);
          lastSyncedId.current = activeDataset.id;
        }
        const result = await querySqlAgentStream(activeDataset.id, trimmed, () => {});
        setThread((prev) => [...prev, result]);
      } catch {
        const fallback = runDeterministicQuery(activeDataset, trimmed);
        setThread((prev) => [
          ...prev,
          {
            ...fallback,
            interpretation: `${fallback.interpretation} (SQL agent unavailable — local deterministic parser used.)`,
          },
        ]);
      } finally {
        setAgentBusy(false);
        setPendingQuestion(null);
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
