"use client";

import { useEffect, useState } from "react";
import {
  getModelSelection,
  selectModelProvider,
  testModelConnection,
  type ModelConnectionStatus,
  type ModelProvider,
} from "@/lib/agentClient";

type DisplayStatus = ModelConnectionStatus["status"] | "loading" | "not_tested" | "checking";

const PROVIDERS: { id: ModelProvider; label: string }[] = [
  { id: "azure", label: "Azure OpenAI" },
  { id: "llama_cpp", label: "Gemma 4 E2B · local" },
];

const STATUS_LABELS: Record<DisplayStatus, string> = {
  loading: "Loading…",
  not_tested: "Not checked",
  checking: "Checking…",
  connected: "Connected",
  not_configured: "Not configured",
  failed: "Connection failed",
  unavailable: "Unavailable",
};

const STATUS_COLORS: Record<DisplayStatus, string> = {
  loading: "bg-[#9ca3af]",
  not_tested: "bg-[#9ca3af]",
  checking: "bg-[#d97706]",
  connected: "bg-[#15803d]",
  not_configured: "bg-[#d97706]",
  failed: "bg-[#b91c1c]",
  unavailable: "bg-[#b91c1c]",
};

export function ModelProviderSwitcher() {
  const [provider, setProvider] = useState<ModelProvider | null>(null);
  const [status, setStatus] = useState<DisplayStatus>("loading");
  const [message, setMessage] = useState("Loading the active model selection.");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let mounted = true;
    getModelSelection()
      .then((selection) => {
        if (!mounted) return;
        setProvider(selection.provider);
        setStatus(selection.configured ? "not_tested" : "not_configured");
        setMessage(
          selection.configured
            ? `${selection.label} is selected. Test it before running an analysis.`
            : `Set ${selection.missing.join(", ")} in the backend environment.`,
        );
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
      const selection = await selectModelProvider(nextProvider);
      setProvider(selection.provider);
      setStatus(selection.configured ? "not_tested" : "not_configured");
      setMessage(
        selection.configured
          ? `${selection.label} is selected. Test it before running an analysis.`
          : `Set ${selection.missing.join(", ")} in the backend environment.`,
      );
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
    } catch {
      setStatus("unavailable");
      setMessage("The connection check failed. Try again or check the API service.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="space-y-2 border border-[#e5e7eb] bg-white p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[12px] font-medium text-[#111827]">Model provider</span>
        <span
          className="inline-flex items-center gap-1.5 text-[11px] text-[#374151]"
          role="status"
          aria-live="polite"
        >
          <span
            className={`h-2 w-2 rounded-full ${STATUS_COLORS[status]}`}
            aria-hidden="true"
          />
          {STATUS_LABELS[status]}
        </span>
      </div>
      <div className="grid grid-cols-2 gap-1" role="group" aria-label="Choose model provider">
        {PROVIDERS.map((item) => (
          <button
            key={item.id}
            type="button"
            aria-pressed={provider === item.id}
            disabled={busy || status === "loading"}
            onClick={() => changeProvider(item.id)}
            className={`min-h-9 border px-1.5 py-1 text-[10px] leading-tight hover:border-[#6b7280] disabled:cursor-wait disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111827] ${
              provider === item.id
                ? "border-[#111827] bg-[#111827] text-white"
                : "border-[#e5e7eb] text-[#374151]"
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>
      <p className="text-[11px] leading-snug text-[#4b5563]">{message}</p>
      <button
        type="button"
        onClick={checkConnection}
        disabled={busy || !provider || status === "loading"}
        className="w-full border border-[#e5e7eb] px-2 py-1.5 text-left text-[11px] text-[#111827] hover:border-[#6b7280] disabled:cursor-wait disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111827]"
      >
        {status === "checking" ? "Checking model…" : "Test selected model"}
      </button>
    </section>
  );
}
