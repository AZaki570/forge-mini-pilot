import type { HowComputed } from "./types";

const text = (value: unknown): string => (typeof value === "string" ? value.trim() : "");
const list = (value: unknown): string[] =>
  Array.isArray(value) ? value.map(text).filter((item) => item !== "") : [];

/** The backend's `how_computed` (snake case, optional fields) as the typed object, or undefined when it says nothing usable. */
export function mapHowComputed(raw: unknown): HowComputed | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const r = raw as Record<string, unknown>;
  const summary = text(r.summary);
  const steps = list(r.steps);
  const columns = (Array.isArray(r.columns) ? r.columns : [])
    .map((c) => {
      const o = (c ?? {}) as Record<string, unknown>;
      const level = text(o.level);
      return { name: text(o.name), meaning: text(o.meaning), level: level || null, usedFor: text(o.used_for) };
    })
    .filter((c) => c.name !== "");
  const assumptions = list(r.assumptions);
  if (!summary && steps.length === 0 && columns.length === 0 && assumptions.length === 0) return undefined;
  return {
    method: r.method === "form" ? "form" : "sql",
    checkedBy: text(r.checked_by) || undefined,
    summary,
    steps,
    columns,
    assumptions,
  };
}
