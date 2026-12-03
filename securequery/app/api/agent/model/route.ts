import { NextResponse } from "next/server";

const DEFAULT_AGENT_URL = "http://127.0.0.1:8000";

export async function GET() {
  const base = process.env.SQL_AGENT_URL?.replace(/\/$/, "") ?? DEFAULT_AGENT_URL;
  try {
    const upstream = await fetch(`${base}/v1/model`, { cache: "no-store" });
    return NextResponse.json(await upstream.json(), { status: upstream.status });
  } catch {
    return NextResponse.json(
      { detail: "The agent API could not be reached." },
      { status: 503 },
    );
  }
}

export async function POST(request: Request) {
  let body: { provider?: string };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON body" }, { status: 400 });
  }
  if (body.provider !== "azure" && body.provider !== "llama_cpp") {
    return NextResponse.json({ detail: "Unsupported model provider" }, { status: 422 });
  }

  const base = process.env.SQL_AGENT_URL?.replace(/\/$/, "") ?? DEFAULT_AGENT_URL;
  try {
    const upstream = await fetch(`${base}/v1/model`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
    return NextResponse.json(await upstream.json(), { status: upstream.status });
  } catch {
    return NextResponse.json(
      { detail: "The agent API could not be reached." },
      { status: 503 },
    );
  }
}
