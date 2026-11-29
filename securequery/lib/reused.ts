import type { Reused } from "./types";

/** Reads `metadata.reused` from the backend (snake_case); anything malformed means "not reused". */
export function mapReused(raw: unknown): Reused | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const value = raw as { at?: unknown; calls_saved?: unknown; tokens_saved?: unknown };
  if (typeof value.at !== "string" || Number.isNaN(Date.parse(value.at))) return undefined;
  const count = (n: unknown) => (typeof n === "number" && Number.isFinite(n) && n > 0 ? Math.round(n) : null);
  return { at: value.at, callsSaved: count(value.calls_saved), tokensSaved: count(value.tokens_saved) };
}

/** "Reused a verified answer from Nov 28, 3:14 PM · about 12,400 tokens saved". */
export function reusedLine(reused: Reused): string {
  const when = new Date(reused.at).toLocaleString("en-US", {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
  const saved = reused.tokensSaved
    ? `about ${reused.tokensSaved.toLocaleString("en-US")} tokens saved`
    : reused.callsSaved
      ? `about ${reused.callsSaved} model calls saved`
      : null;
  return ["Reused a verified answer from " + when, saved].filter(Boolean).join(" · ");
}
