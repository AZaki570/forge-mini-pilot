"use client";

import { useCallback, useEffect, useState } from "react";
import { ArrowRight, Cloud, Loader2, LockKeyhole, RefreshCw } from "lucide-react";
import {
  getModelSelection,
  selectModelProvider,
  testModelConnection,
  type ModelConnectionStatus,
  type ModelProvider,
} from "@/lib/agentClient";

type DisplayStatus = ModelConnectionStatus["status"] | "loading" | "not_tested" | "checking";

const STATUS_LABELS: Record<DisplayStatus, string> = {
  loading: "Loading",
  not_tested: "Not tested",
  checking: "Checking",
  connected: "Connected",
  not_configured: "Setup needed",
  failed: "Check failed",
  unavailable: "API offline",
};

const STATUS_COLORS: Record<DisplayStatus, { dot: string; pill: string }> = {
  loading: { dot: "bg-[#9ca3af]", pill: "bg-[#f1f0f4]" },
  not_tested: { dot: "bg-[#9ca3af]", pill: "bg-[#f1f0f4]" },
  checking: { dot: "bg-[#d97706]", pill: "bg-[#fdf3e1]" },
  connected: { dot: "bg-[#15803d]", pill: "bg-[#e6f4ea]" },
  not_configured: { dot: "bg-[#d97706]", pill: "bg-[#fdf3e1]" },
  failed: { dot: "bg-[#b91c1c]", pill: "bg-[#fbeaea]" },
  unavailable: { dot: "bg-[#b91c1c]", pill: "bg-[#fbeaea]" },
};

/** Azure OpenAI is the only model provider users can select in SecureQuery. */
export function ModelProviderSwitcher() {
  const [provider, setProvider] = useState<ModelProvider | null>(null);
  const [status, setStatus] = useState<DisplayStatus>("loading");
  const [message, setMessage] = useState("Checking model status…");
  const [missing, setMissing] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  const applySelection = useCallback((selection: {
    provider: ModelProvider;
    label: string;
    configured: boolean;
    missing: string[];
  }) => {
    setProvider(selection.provider);
    setMissing(selection.missing ?? []);

    if (selection.provider !== "azure") {
      setStatus("not_tested");
      setMessage("Switch to Azure OpenAI to continue.");
      return;
    }

    setStatus(selection.configured ? "not_tested" : "not_configured");
    setMessage(
      selection.configured
        ? "Test the connection before asking a question."
        : "Azure settings are missing on the agent API.",
    );
  }, []);

  const loadSelection = useCallback(async () => {
    setBusy(true);
    setStatus("loading");
    setMessage("Checking model status…");
    try {
      applySelection(await getModelSelection());
    } catch {
      setProvider(null);
      setStatus("unavailable");
      setMessage("Agent API is offline. Start the server, then retry.");
    } finally {
      setBusy(false);
    }
  }, [applySelection]);

  useEffect(() => {
    void loadSelection();
  }, [loadSelection]);

  const switchToAzure = async () => {
    if (busy) return;
    setBusy(true);
    setStatus("loading");
    setMessage("Switching to Azure OpenAI…");
    try {
      applySelection(await selectModelProvider("azure"));
    } catch {
      setStatus("failed");
      setMessage("Could not switch to Azure OpenAI. Check the agent API and retry.");
    } finally {
      setBusy(false);
    }
  };

  const checkConnection = async () => {
    if (busy || provider !== "azure") return;
    setBusy(true);
    setStatus("checking");
    setMessage("Testing Azure OpenAI…");
    try {
      const result = await testModelConnection();
      setStatus(result.status);
      setMessage(
        result.status === "connected"
          ? "Connection successful. Azure OpenAI is ready to use."
          : result.status === "not_configured"
            ? "Azure settings are missing on the agent API."
            : result.message,
      );
      setMissing(result.missing ?? []);
    } catch {
      setStatus("unavailable");
      setMessage("Could not reach the agent API. Check the server and retry.");
    } finally {
      setBusy(false);
    }
  };

  const needsSwitch = provider !== null && provider !== "azure";
  const retryApi = provider === null && status === "unavailable";
  const action = needsSwitch ? switchToAzure : retryApi ? loadSelection : checkConnection;
  const actionLabel = needsSwitch
    ? "Switch to Azure"
    : retryApi
      ? "Retry"
      : status === "checking"
        ? "Checking…"
        : status === "connected"
          ? "Test again"
          : status === "failed" || status === "unavailable"
            ? "Try again"
            : status === "not_configured"
              ? "Check setup"
              : "Test connection";
  const statusLabel = needsSwitch ? "Switch needed" : STATUS_LABELS[status];
  const colors = needsSwitch
    ? { dot: "bg-[#d97706]", pill: "bg-[#fdf3e1]" }
    : STATUS_COLORS[status];

  return (
    <section
      data-tour="model-selector"
      aria-labelledby="model-card-title"
      className="space-y-2.5 rounded-lg border border-[#e4deee] bg-white p-3"
    >
      <div className="flex min-w-0 items-center gap-2">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[#f1ecf8] text-[#4e2a84]">
          <Cloud className="h-4 w-4" strokeWidth={1.8} aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <h2 id="model-card-title" className="truncate text-[13px] font-semibold leading-tight text-[#1c1a22]">Azure OpenAI</h2>
          <span
            className={`mt-1 inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[12px] font-medium leading-tight text-[#3d3a45] ${colors.pill}`}
            role="status"
            aria-live="polite"
          >
            <span className={`h-1.5 w-1.5 rounded-full ${colors.dot}`} aria-hidden="true" />
            {statusLabel}
          </span>
        </div>
      </div>

      {(status !== "not_tested" || needsSwitch) && (
        <p
          aria-live="polite"
          className={`text-[12px] leading-snug ${status === "failed" || status === "unavailable" ? "text-[#8f1d1d]" : "text-[#55525e]"}`}
        >
          {message}
        </p>
      )}

      {status === "not_configured" && missing.length > 0 && (
        <div className="rounded-md bg-[#fdf8eb] px-2.5 py-2 text-[12px] leading-relaxed text-[#6b4a0a]">
          <p className="font-medium">Missing API settings:</p>
          <p className="mt-1 break-words font-mono">{missing.join(" · ")}</p>
        </div>
      )}

      <button
        type="button"
        onClick={action}
        disabled={busy || (status === "loading" && provider === null)}
        className={`inline-flex min-h-9 w-full items-center justify-center gap-2 rounded-md px-3 py-2 text-[12px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] disabled:cursor-wait disabled:opacity-60 ${
          status === "not_tested" || needsSwitch || retryApi
            ? "bg-[#4e2a84] text-white hover:bg-[#3b1f66]"
            : "border border-[#d4d0dd] bg-white text-[#3d3a45] hover:border-[#4e2a84] hover:text-[#4e2a84]"
        }`}
      >
        {busy ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden />
        ) : needsSwitch ? (
          <ArrowRight className="h-3.5 w-3.5" aria-hidden />
        ) : retryApi ? (
          <RefreshCw className="h-3.5 w-3.5" aria-hidden />
        ) : (
          <Cloud className="h-3.5 w-3.5" aria-hidden />
        )}
        {busy
          ? status === "checking"
            ? "Testing connection…"
            : needsSwitch
              ? "Switching to Azure…"
              : "Loading model status…"
          : actionLabel}
      </button>

      <p className="flex items-center gap-1.5 border-t border-[#efecf4] pt-2 text-[12px] leading-snug text-[#6b6875]">
        <LockKeyhole className="mt-0.5 h-3 w-3 shrink-0" aria-hidden />
        Test sends no cohort records.
      </p>
    </section>
  );
}
