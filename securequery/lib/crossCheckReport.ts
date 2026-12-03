import type { CrossCheckResult } from "./types";

const REASON_LIMIT = 500; // the data-team endpoint accepts at most this many characters

/** One value-free line describing why an answer could not be verified, for the data team. */
export function reasonForReport(cross: CrossCheckResult | null | undefined): string | null {
  if (!cross) return null;
  const parts: string[] = [];
  if (cross.category) parts.push(`[${cross.category}]`);
  parts.push(cross.explanation ?? cross.reason ?? "The two checks did not agree.");
  for (const method of cross.methods ?? []) {
    const state = method.outcome === "failed" ? `failed${method.detail ? ` (${method.detail})` : ""}` : "answered";
    parts.push(`${method.name}: ${state}.`);
  }
  const text = parts.join(" ");
  return text.length > REASON_LIMIT ? `${text.slice(0, REASON_LIMIT - 1)}…` : text;
}

/** Rows to show for "what each method did": plain facts only. */
export function describeMethod(method: NonNullable<CrossCheckResult["methods"]>[number]): string[] {
  if (method.outcome === "failed") return [(method.detail ?? "It could not produce an answer.").replace(/[.\s]+$/, "")];
  const facts: string[] = [];
  if (method.unit) facts.push(`counted ${method.unit}`);
  if (method.shape) facts.push(method.shape === "table" ? `returned a table (${method.rows ?? 0} rows)` : "returned a single value");
  if (method.columns_used.length) facts.push(`used ${method.columns_used.join(", ")}`);
  return facts;
}
