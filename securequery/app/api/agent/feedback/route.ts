import { NextResponse } from "next/server";

const DEFAULT_AGENT_URL = "http://127.0.0.1:8000";

export async function POST(request: Request) {
  let body: { question?: string; sql?: string; cross_check_status?: string; rating?: string; note?: string | null };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON body" }, { status: 400 });
  }

  const question = body.question?.trim();
  if (!question) {
    return NextResponse.json({ detail: "question is required" }, { status: 422 });
  }

  const base = process.env.SQL_AGENT_URL?.replace(/\/$/, "") ?? DEFAULT_AGENT_URL;

  try {
    // Only these fields are forwarded; result rows never leave the browser this way.
    const upstream = await fetch(`${base}/v1/feedback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, sql: body.sql, cross_check_status: body.cross_check_status, rating: body.rating, note: body.note ?? null }),
      cache: "no-store",
    });
    const data = await upstream.json();
    return NextResponse.json(data, { status: upstream.status });
  } catch (err) {
    const message = err instanceof Error ? err.message : "Failed to reach SQL agent";
    return NextResponse.json({ detail: message }, { status: 502 });
  }
}
