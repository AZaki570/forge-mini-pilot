import { NextResponse } from "next/server";

const DEFAULT_AGENT_URL = "http://127.0.0.1:8000";

export async function GET() {
  const base = process.env.SQL_AGENT_URL?.replace(/\/$/, "") ?? DEFAULT_AGENT_URL;
  try {
    const res = await fetch(`${base}/health`, {
      cache: "no-store",
      signal: AbortSignal.timeout(3_000),
    });
    const data = await res.json().catch(() => null);
    return NextResponse.json({
      nextjs: "ok",
      agentUrl: base,
      agent: data,
      reachable: res.ok && data !== null,
    });
  } catch {
    return NextResponse.json(
      {
        nextjs: "ok",
        agentUrl: base,
        reachable: false,
        agent: null,
      },
      { status: 503 },
    );
  }
}
