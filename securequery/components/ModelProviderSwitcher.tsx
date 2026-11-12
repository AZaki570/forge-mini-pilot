"use client";

import { useEffect, useState } from "react";
import { ChevronDown, Loader2, Lock, Zap } from "lucide-react";
import {
  getModelSelection,
  selectModelProvider,
  testModelConnection,
  type ModelConnectionStatus,
  type ModelProvider,
} from "@/lib/agentClient";

type DisplayStatus = ModelConnectionStatus["status"] | "loading" | "not_tested" | "checking";

const PROVIDERS: { id: ModelProvider; label: string; detail: string }[] = [
  { id: "azure", label: "Azure OpenAI", detail: "Cloud" },
  { id: "llama_cpp", label: "Gemma 4 E2B", detail: "Runs locally" },
];

const STATUS_LABELS: Record<DisplayStatus, string> = {
  loading: "Loading…",
  not_tested: "Not tested",
  checking: "Checking…",
  connected: "Connected",
  not_configured: "Not configured",
  failed: "Connection failed",
  unavailable: "Unavailable",
};

// dot colour + pill tint (text stays dark enough for contrast on each tint)
const STATUS_COLORS: Record<DisplayStatus, { dot: string; pill: string }> = {
  loading: { dot: "bg-[#9ca3af]", pill: "bg-[#f1f0f4]" },
  not_tested: { dot: "bg-[#9ca3af]", pill: "bg-[#f1f0f4]" },
  checking: { dot: "bg-[#d97706]", pill: "bg-[#fdf3e1]" },
  connected: { dot: "bg-[#15803d]", pill: "bg-[#e6f4ea]" },
  not_configured: { dot: "bg-[#d97706]", pill: "bg-[#fdf3e1]" },
  failed: { dot: "bg-[#b91c1c]", pill: "bg-[#fbeaea]" },
  unavailable: { dot: "bg-[#b91c1c]", pill: "bg-[#fbeaea]" },
};

export function ModelProviderSwitcher() {
  const [provider, setProvider] = useState<ModelProvider | null>(null);
  const [status, setStatus] = useState<DisplayStatus>("loading");
  const [message, setMessage] = useState("Loading the active model selection.");
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const applySelection = (selection: { provider: ModelProvider; label: string; configured: boolean; missing: string[] }) => {
    setProvider(selection.provider);
    setStatus(selection.configured ? "not_tested" : "not_configured");
    setMessage(
      selection.configured
        ? `${selection.label} is selected. Test it before you run an analysis.`
        : `Set ${selection.missing.join(", ")} in the backend environment.`,
    );
  };

  useEffect(() => {
    let mounted = true;
    getModelSelection()
      .then((selection) => {
        if (mounted) applySelection(selection);
      })
      .catch(() => {
        if (!mounted) return;
        setStatus("unavailable");
        setMessage("The agent API could not be reached. Start it and try again.");
      });
    return () => {
      mounted = false;
    };
  }, []);

  const changeProvider = async (nextProvider: ModelProvider) => {
    if (busy || nextProvider === provider) return;
    setBusy(true);
    setStatus("loading");
    setMessage("Switching the active model.");
    try {
      applySelection(await selectModelProvider(nextProvider));
    } catch {
      setStatus("failed");
      setMessage("The model could not be selected. Check that the agent API is running.");
    } finally {
      setBusy(false);
    }
  };

  const checkConnection = async () => {
    if (!provider || busy) return;
    setBusy(true);
    setStatus("checking");
    setMessage("Sending a short structured request without dataset data.");
    try {
      const result = await testModelConnection();
      setStatus(result.status);
      setMessage(result.message);
      setExpanded(false); // a working connection folds into the compact bar
    } catch {
      setStatus("unavailable");
      setMessage("The connection check failed. Try again or check the API service.");
    } finally {
      setBusy(false);
    }
  };

  const selectionLocked = busy || status === "loading";

  // Radio-group keyboard model: arrows move and select, one tab stop for the group.
  const onRadioKeys = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const keys: Record<string, number> = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 };
    const step = keys[event.key];
    if (!step || selectionLocked) return;
    event.preventDefault();
    const current = Math.max(0, PROVIDERS.findIndex((item) => item.id === provider));
    const next = PROVIDERS[(current + step + PROVIDERS.length) % PROVIDERS.length];
    changeProvider(next.id);
    event.currentTarget.querySelector<HTMLButtonElement>(`[data-provider="${next.id}"]`)?.focus();
  };

  // First action is a call to action; once tested it steps back to an outline button.
  const untested = status === "not_tested";

  const active = PROVIDERS.find((item) => item.id === provider);
  if (status === "connected" && !expanded && active) {
    return (
      <button
        type="button"
        onClick={() => setExpanded(true)}
        aria-expanded={false}
        aria-label={`Model provider: ${active.label}, connected. Change or retest.`}
        className="flex w-full items-center gap-2 rounded-lg border border-[#e4deee] bg-white px-3 py-2 text-left hover:border-[#c9b8e6] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84]"
      >
        <span className={`h-2 w-2 shrink-0 rounded-full ${STATUS_COLORS.connected.dot}`} aria-hidden="true" />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-medium leading-tight text-[#1c1a22]">{active.label}</span>
          <span className="block text-[12px] leading-tight text-[#55525e]">Connected</span>
        </span>
        <ChevronDown className="h-4 w-4 shrink-0 text-[#6b6875]" aria-hidden />
      </button>
    );
  }

  return (
    <section className="space-y-3 rounded-lg border border-[#e4deee] bg-white p-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-[13px] font-semibold text-[#1c1a22]">Model provider</h2>
        {status === "connected" && (
          <button
            type="button"
            onClick={() => setExpanded(false)}
            aria-label="Collapse model provider"
            className="-m-1 ml-auto rounded p-1 text-[#6b6875] hover:text-[#1c1a22] focus-visible:outline-2 focus-visible:outline-[#4e2a84]"
          >
            <ChevronDown className="h-4 w-4 rotate-180" aria-hidden />
          </button>
        )}
        <span
          className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[12px] font-medium text-[#3d3a45] ${STATUS_COLORS[status].pill}`}
          role="status"
          aria-live="polite"
        >
          <span className={`h-1.5 w-1.5 rounded-full ${STATUS_COLORS[status].dot}`} aria-hidden="true" />
          {STATUS_LABELS[status]}
        </span>
      </div>

      <div className="space-y-1.5" role="radiogroup" aria-label="Choose model provider" onKeyDown={onRadioKeys}>
        {PROVIDERS.map((item) => {
          const active = provider === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="radio"
              aria-checked={active}
              tabIndex={active || (provider === null && item.id === PROVIDERS[0].id) ? 0 : -1}
              data-provider={item.id}
              aria-disabled={selectionLocked}
              onClick={() => !selectionLocked && changeProvider(item.id)}
              className={`flex w-full items-center gap-2.5 rounded-md border px-2.5 py-2 text-left motion-safe:transition-colors aria-disabled:cursor-wait aria-disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
                active
                  ? "border-[#4e2a84] bg-[#f4f0fa]"
                  : "border-[#e6e4eb] hover:border-[#c9b8e6] hover:bg-[#faf9fc]"
              }`}
            >
              <span
                aria-hidden="true"
                className={`flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-full border ${
                  active ? "border-[#4e2a84]" : "border-[#b9b5c4]"
                }`}
              >
                {active && <span className="h-1.5 w-1.5 rounded-full bg-[#4e2a84]" />}
              </span>
              <span className="min-w-0">
                <span className="block text-[13px] font-medium leading-tight text-[#1c1a22]">{item.label}</span>
                <span className="block text-[12px] leading-tight text-[#6b6875]">{item.detail}</span>
              </span>
            </button>
          );
        })}
      </div>

      <p
        aria-live="polite"
        className={`text-[12px] leading-snug ${status === "failed" || status === "unavailable" ? "text-[#8f1d1d]" : "text-[#55525e]"}`}
      >
        {message}
      </p>

      <button
        type="button"
        onClick={checkConnection}
        disabled={busy || !provider || status === "loading"}
        className={`inline-flex min-h-9 w-full items-center justify-center gap-1.5 rounded-md border border-[#4e2a84] px-2 py-1.5 text-[13px] font-semibold motion-safe:transition-colors disabled:cursor-wait disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] ${
          untested ? "bg-[#4e2a84] text-white hover:bg-[#3b1f66]" : "text-[#4e2a84] hover:bg-[#f4f0fa]"
        }`}
      >
        {status === "checking" ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden />
        ) : (
          <Zap className="h-3.5 w-3.5" aria-hidden />
        )}
        {status === "checking" ? "Checking…" : "Test connection"}
      </button>

      <p className="flex items-start gap-1.5 border-t border-[#efecf4] pt-2.5 text-[12px] leading-snug text-[#6b6875]">
        <Lock className="mt-0.5 h-3 w-3 shrink-0" aria-hidden />
        The model sees your question and the schema, not patient rows.
      </p>
    </section>
  );
}
