import { NextResponse } from "next/server";

const DEFAULT_AGENT_URL = "http://127.0.0.1:8000";

export async function POST(request: Request) {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON body" }, { status: 400 });
  }

  const base = process.env.SQL_AGENT_URL?.replace(/\/$/, "") ?? DEFAULT_AGENT_URL;

  try {
    const upstream = await fetch(`${base}/v1/datasets/mount`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
      signal: AbortSignal.timeout(20_000),
    });
    const data = await upstream.json();
    if (!upstream.ok) {
      return NextResponse.json(
        { detail: data.detail ?? "Mount failed" },
        { status: upstream.status },
      );
    }
    return NextResponse.json(data);
  } catch (err) {
    const timedOut = err instanceof Error && err.name === "TimeoutError";
    const message = timedOut
      ? "The SecureQuery server didn't respond within 20 seconds. Make sure the backend is running, then try again."
      : "Couldn't reach the SecureQuery server. Start the backend (npm run dev:api) and try again.";
    return NextResponse.json({ detail: message }, { status: 502 });
  }
}
