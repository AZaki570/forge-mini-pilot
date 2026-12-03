// "Remember on this device": IndexedDB storage for datasets the user opted to keep.
// Everything here fails soft. Storage can be blocked, full or hang (private windows),
// so each call resolves to a value the caller can act on instead of throwing.
import type { AnalysisResult, Dataset } from "@/lib/types";
import { restoreThread, THREAD_VERSION } from "@/lib/threadShape";
import { BROWSER_STORAGE_ALLOWED } from "./storagePolicy";

const DB_NAME = "securequery";
const DB_VERSION = 1;
const STORES = ["datasets", "threads", "pins", "meta"] as const;
type Store = (typeof STORES)[number];

export interface Pin {
  id: string;
  question: string;
}

export interface RememberedState {
  datasets: Dataset[];
  pins: Record<string, Pin[]>;
  activeId: string | null;
}

let dbPromise: Promise<IDBDatabase> | null = null;

function openDb(): Promise<IDBDatabase> {
  // A build that keeps nothing in the browser never opens the database, so nothing is created or written.
  if (!BROWSER_STORAGE_ALLOWED) return Promise.reject(new Error("Browser storage is off"));
  if (dbPromise) return dbPromise;
  dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
    if (typeof indexedDB === "undefined") return reject(new Error("IndexedDB unavailable"));
    const request = indexedDB.open(DB_NAME, DB_VERSION);
    request.onupgradeneeded = () => {
      for (const name of STORES) {
        if (!request.result.objectStoreNames.contains(name)) request.result.createObjectStore(name);
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("IndexedDB open failed"));
    request.onblocked = () => reject(new Error("IndexedDB blocked"));
  });
  // A failed open must not poison later attempts.
  dbPromise.catch(() => {
    dbPromise = null;
  });
  return dbPromise;
}

function request<T>(store: Store, mode: IDBTransactionMode, run: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return openDb().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const tx = db.transaction(store, mode);
        const req = run(tx.objectStore(store));
        tx.oncomplete = () => resolve(req.result);
        tx.onerror = () => reject(tx.error ?? new Error("IndexedDB transaction failed"));
        tx.onabort = () => reject(tx.error ?? new Error("IndexedDB transaction aborted"));
      }),
  );
}

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T | null> {
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve(null), ms);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      () => {
        clearTimeout(timer);
        resolve(null);
      },
    );
  });
}

/** Reads every remembered dataset. Null when storage is unavailable or too slow, so the app can start without it. */
export function loadRemembered(timeoutMs = 2500): Promise<RememberedState | null> {
  const read = async (): Promise<RememberedState> => {
    const [datasets, ids, pinsList, active] = await Promise.all([
      request<Dataset[]>("datasets", "readonly", (s) => s.getAll()),
      request<IDBValidKey[]>("pins", "readonly", (s) => s.getAllKeys()),
      request<Pin[][]>("pins", "readonly", (s) => s.getAll()),
      request<string | undefined>("meta", "readonly", (s) => s.get("activeId")),
    ]);
    const pins: Record<string, Pin[]> = {};
    ids.forEach((key, i) => {
      pins[String(key)] = pinsList[i] ?? [];
    });
    const valid = datasets.filter(
      (d) => d && Array.isArray(d.rows) && Array.isArray(d.columns) && Array.isArray(d.dictionary),
    );
    return { datasets: valid.map((d) => ({ ...d, remember: true })), pins, activeId: active ?? null };
  };
  return withTimeout(read(), timeoutMs);
}

async function attempt(work: () => Promise<unknown>): Promise<boolean> {
  try {
    await work();
    return true;
  } catch {
    return false;
  }
}

/** Resolves false when nothing was written (quota, blocked, uncloneable data). */
export const saveRememberedDataset = (dataset: Dataset) =>
  attempt(() => request("datasets", "readwrite", (s) => s.put({ ...dataset, remember: true }, dataset.id)));

export const saveThread = (datasetId: string, thread: AnalysisResult[]) =>
  attempt(() => request("threads", "readwrite", (s) => s.put({ v: THREAD_VERSION, thread }, datasetId)));

export async function loadThread(datasetId: string): Promise<AnalysisResult[] | null> {
  const found = await withTimeout(request<unknown>("threads", "readonly", (s) => s.get(datasetId)), 2500);
  const restored = restoreThread(found);
  // A saved conversation the app can no longer read is deleted so it cannot break every later load.
  if (found !== null && found !== undefined && !restored) void attempt(() => request("threads", "readwrite", (s) => s.delete(datasetId)));
  return restored;
}

export const savePins = (datasetId: string, pins: Pin[]) =>
  attempt(() => request("pins", "readwrite", (s) => s.put(pins, datasetId)));

export const saveActiveId = (id: string | null) =>
  attempt(() =>
    id === null
      ? request("meta", "readwrite", (s) => s.delete("activeId"))
      : request("meta", "readwrite", (s) => s.put(id, "activeId")),
  );

/** Removes a dataset's rows, thread and pins. Used when the toggle goes off, a dataset is removed or replaced. */
export async function forgetDataset(datasetId: string): Promise<void> {
  await attempt(() => request("datasets", "readwrite", (s) => s.delete(datasetId)));
  await attempt(() => request("threads", "readwrite", (s) => s.delete(datasetId)));
  await attempt(() => request("pins", "readwrite", (s) => s.delete(datasetId)));
}
