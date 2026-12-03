import { useEffect, useState } from "react";
import type { Dataset } from "./types";

/** Datasets above this many cells (rows x columns) get a loading screen for pages that scan every row. */
export const HEAVY_CELLS = 150_000;

const caches = new Map<string, WeakMap<object, unknown>>();

/** Compute once per (name, subject) and keep the result while the subject object lives. */
export function cached<T extends object, R>(name: string, subject: T, compute: (s: T) => R): R {
  let bucket = caches.get(name);
  if (!bucket) {
    bucket = new WeakMap();
    caches.set(name, bucket);
  }
  if (bucket.has(subject)) return bucket.get(subject) as R;
  const value = compute(subject);
  bucket.set(subject, value);
  return value;
}

/** Store a result computed elsewhere (by a background run), unless the page already computed it. */
export function seed<R>(name: string, subject: object, value: R): void {
  let bucket = caches.get(name);
  if (!bucket) {
    bucket = new WeakMap();
    caches.set(name, bucket);
  }
  if (!bucket.has(subject)) bucket.set(subject, value);
}

/** Run a step-by-step computation to the end in one go (what a page does when it needs the result now). */
export function drain<R>(steps: Generator<void, R>): R {
  let next = steps.next();
  while (!next.done) next = steps.next();
  return next.value;
}

export function isCached(name: string, subject: object): boolean {
  return caches.get(name)?.has(subject) ?? false;
}

/**
 * Fill a page's caches ahead of time (the same ones `useHeavyReady` checks), so opening the page finds the work done.
 * Safe to call again: a dataset already prepared for `name` is skipped.
 */
export function warmUp(name: string, dataset: Dataset, prepare: (d: Dataset) => void): void {
  cached(`${name}:gate`, dataset, (d) => {
    prepare(d);
    return true;
  });
}

export function datasetWeight(dataset: Dataset): number {
  return dataset.rows.length * dataset.columns.length;
}

export function isHeavy(dataset: Dataset): boolean {
  return datasetWeight(dataset) > HEAVY_CELLS;
}

/**
 * False while a large dataset is being prepared for a page. The first paint (the loading screen) happens
 * before the heavy work starts, so the page never looks frozen. Results are cached: coming back is instant.
 * `prepare` must be a stable function (module level) that fills the caches the page then reads.
 */
export function useHeavyReady(name: string, dataset: Dataset | null, prepare: (d: Dataset) => void): boolean {
  const [doneFor, setDoneFor] = useState<Dataset | null>(null);
  const gate = `${name}:gate`;
  const needsWork = dataset !== null && isHeavy(dataset) && !isCached(gate, dataset);

  useEffect(() => {
    if (!dataset || !needsWork) return;
    // Two timers: let React commit and the browser paint the loading screen before the long task starts.
    const id = window.setTimeout(() => {
      cached(gate, dataset, (d) => {
        prepare(d);
        return true;
      });
      setDoneFor(dataset);
    }, 50);
    return () => window.clearTimeout(id);
  }, [dataset, needsWork, gate, prepare]);

  if (!dataset) return true;
  return !needsWork || doneFor === dataset;
}
