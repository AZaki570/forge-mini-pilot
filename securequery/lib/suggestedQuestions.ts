import type { ColumnMeta, Dataset } from "./types";

const ID_LIKE = /(^|_)(id|uuid|mrn|key|index)$|^(id|mrn)_|_id_/i;

function readable(name: string): string {
  return name.replace(/_/g, " ");
}

function usable(columns: ColumnMeta[], kind: ColumnMeta["kind"]): ColumnMeta[] {
  return columns.filter((c) => c.kind === kind && !ID_LIKE.test(c.name));
}

/**
 * Starter questions built from the cohort's own columns (no model call).
 * Deterministic: same dataset, same prompts. Falls back to nothing when the
 * schema has no usable measure, so the UI shows only the input.
 */
export function suggestQuestions(
  dataset: Pick<Dataset, "columns">,
  limit = 5,
): string[] {
  const measures = usable(dataset.columns, "continuous");
  const groups = usable(dataset.columns, "categorical").filter(
    (c) => !/date|time/i.test(c.name),
  );
  const out: string[] = [];

  const [m1, m2] = measures;
  const [g1, g2] = groups;

  if (m1 && g1) out.push(`What is the average ${readable(m1.name)} by ${readable(g1.name)}?`);
  if (m1) out.push(`Show the distribution of ${readable(m1.name)}.`);
  if (g1) out.push(`How many patients are in each ${readable(g1.name)} group?`);
  if (m2 && g1) out.push(`Compare ${readable(m2.name)} across ${readable(g1.name)} groups.`);
  if (m1 && m2) out.push(`Is ${readable(m1.name)} related to ${readable(m2.name)}?`);
  if (m1 && g2) out.push(`What is the average ${readable(m1.name)} by ${readable(g2.name)}?`);

  return [...new Set(out)].slice(0, limit);
}
