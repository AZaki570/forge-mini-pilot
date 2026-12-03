import { NextResponse } from "next/server";

const DEFAULT_AGENT_URL = "http://127.0.0.1:8000";

export async function POST() {
  const base = process.env.SQL_AGENT_URL?.replace(/\/$/, "") ?? DEFAULT_AGENT_URL;
  try {
    const upstream = await fetch(`${base}/v1/connection/test`, {
      method: "POST",
      cache: "no-store",
    });
    return NextResponse.json(await upstream.json(), { status: upstream.status });
  } catch {
    return NextResponse.json(
      {
        provider: "unknown",
        status: "unavailable",
        message: "The agent API could not be reached. Start it and try again.",
        missing: [],
      },
      { status: 503 },
    );
  }
}
