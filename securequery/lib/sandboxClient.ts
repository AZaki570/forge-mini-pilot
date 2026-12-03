import type { SandboxRun, SandboxSchema } from "./sandbox";
import { SANDBOX_MAX_ROWS } from "./sandbox";
import type { PythonInfo, PythonRun } from "./pythonSandbox";

async function readError(res: Response, fallback: string): Promise<Error & { status: number }> {
  let detail = `${fallback} (${res.status})`;
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") detail = body.detail;
  } catch {
    /* keep fallback */
  }
  if (res.status === 502) detail = "Could not reach the SQL service. Check that the backend is running.";
  return Object.assign(new Error(detail), { status: res.status });
}

let remount: ((datasetId: string) => Promise<void>) | null = null;

/** The app registers how to mount the active dataset again; the calls below use it when the server has forgotten it. */
export function setSandboxRemount(fn: ((datasetId: string) => Promise<void>) | null): void {
  remount = fn;
}

/**
 * fetch for a call that needs the dataset on the server. The server keeps mounted datasets in memory only, so a restart
 * (the dev server restarts on every code change) makes it answer "not mounted": mount the dataset again and retry once.
 */
export async function fetchMounted(datasetId: string, input: string, init?: RequestInit): Promise<Response> {
  const res = await fetch(input, init);
  if (res.status !== 404 || !remount) return res;
  const detail = await res.clone().json().then((body: { detail?: unknown }) => String(body.detail ?? "")).catch(() => "");
  if (!/not mounted/i.test(detail)) return res;
  await remount(datasetId);
  return fetch(input, init);
}

export async function runSandboxSql(
  datasetId: string,
  sql: string,
  signal?: AbortSignal,
): Promise<SandboxRun> {
  const res = await fetchMounted(datasetId, "/api/agent/sql/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ dataset_id: datasetId, sql, max_rows: SANDBOX_MAX_ROWS }),
    signal,
  });
  if (!res.ok) throw await readError(res, "Sandbox run failed");
  return (await res.json()) as SandboxRun;
}

export async function fetchSandboxSchema(datasetId: string, signal?: AbortSignal): Promise<SandboxSchema> {
  const res = await fetchMounted(datasetId, `/api/agent/datasets/${encodeURIComponent(datasetId)}/schema`, { signal });
  if (!res.ok) throw await readError(res, "Schema unavailable");
  return (await res.json()) as SandboxSchema;
}

/** Runs the user's own Python in the server's restricted child process. No model is involved. */
export async function runSandboxPython(
  datasetId: string,
  code: string,
  signal?: AbortSignal,
): Promise<PythonRun> {
  const res = await fetchMounted(datasetId, "/api/agent/python/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ dataset_id: datasetId, code }),
    signal,
  });
  if (!res.ok) throw await readError(res, "Python run failed");
  return (await res.json()) as PythonRun;
}

/** Whether Python mode is on and which modules it allows; null when the server cannot say. */
export async function fetchPythonInfo(signal?: AbortSignal): Promise<PythonInfo | null> {
  try {
    const res = await fetch("/api/agent/python/info", { signal });
    if (!res.ok) return null;
    return (await res.json()) as PythonInfo;
  } catch {
    return null;
  }
}
