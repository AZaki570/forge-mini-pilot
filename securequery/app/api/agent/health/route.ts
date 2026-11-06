import { NextResponse } from "next/server";

const DEFAULT_AGENT_URL = "http://127.0.0.1:8000";

export async function GET() {
  const base = process.env.SQL_AGENT_URL?.replace(/\/$/, "") ?? DEFAULT_AGENT_URL;
  try {
    const res = await fetch(`${base}/health`, { cache: "no-store" });
    const data = await res.json();
    return NextResponse.json({
      nextjs: "ok",
      agentUrl: base,
      agent: data,
      reachable: res.ok,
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
