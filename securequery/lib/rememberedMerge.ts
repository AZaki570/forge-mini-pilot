import type { Dataset } from "@/lib/types";

/** Two datasets came from the same import: same id, or the same cohort + dictionary file pair. */
export function sameSource(a: Dataset, b: Dataset): boolean {
  return a.id === b.id || (a.fileName === b.fileName && a.dictionaryFileName === b.dictionaryFileName);
}

/**
 * Mounting a dataset replaces any earlier copy of the same import. The new copy keeps the
 * "remember" choice of what it replaces, and the replaced ids are returned so their stored
 * rows, thread and pins can be deleted (otherwise a reload could bring the old rows back).
 */
export function replaceDataset(prev: Dataset[], incoming: Dataset): { datasets: Dataset[]; droppedIds: string[] } {
  const dropped = prev.filter((d) => sameSource(d, incoming));
  const kept = prev.filter((d) => !sameSource(d, incoming));
  const remember = incoming.remember ?? dropped.some((d) => d.remember);
  return {
    datasets: [...kept, { ...incoming, remember }],
    droppedIds: dropped.map((d) => d.id),
  };
}

/**
 * Start-up merge of this tab's session datasets with the remembered ones. A session copy wins over
 * a remembered copy of the same import (it is newer), and the remembered duplicate is reported so it can be deleted.
 */
export function mergeHydrated(
  session: Dataset[],
  remembered: Dataset[],
): { datasets: Dataset[]; staleRememberedIds: string[] } {
  const stale = remembered.filter((r) => session.some((s) => sameSource(s, r)));
  const fresh = remembered.filter((r) => !stale.includes(r));
  return {
    datasets: [...fresh, ...session.map((d) => ({ ...d, remember: false }))],
    staleRememberedIds: stale.filter((r) => !session.some((s) => s.id === r.id)).map((r) => r.id),
  };
}
