import { NextResponse } from "next/server";

const DEFAULT_AGENT_URL = "http://127.0.0.1:8000";

export async function GET() {
  const base = process.env.SQL_AGENT_URL?.replace(/\/$/, "") ?? DEFAULT_AGENT_URL;
  try {
    const upstream = await fetch(`${base}/v1/python/info`, { cache: "no-store" });
    const data = await upstream.json();
    if (!upstream.ok) {
      return NextResponse.json({ detail: data.detail ?? "Python info unavailable" }, { status: upstream.status });
    }
    return NextResponse.json(data);
  } catch (err) {
    const message = err instanceof Error ? err.message : "Agent unreachable";
    return NextResponse.json({ detail: message }, { status: 502 });
  }
}
