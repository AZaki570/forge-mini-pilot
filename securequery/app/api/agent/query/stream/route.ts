import { NextResponse } from "next/server";

const DEFAULT_AGENT_URL = "http://127.0.0.1:8000";

export async function POST(request: Request) {
  let body: {
    question?: string;
    dataset_id?: string;
    conversation_history?: { role: string; content: string }[];
    scope?: { column?: string; id?: string };
  };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON body" }, { status: 400 });
  }

  const question = body.question?.trim();
  const datasetId = body.dataset_id?.trim();
  const conversationHistory = Array.isArray(body.conversation_history)
    ? body.conversation_history
    : [];
  if (!question) {
    return NextResponse.json({ detail: "question is required" }, { status: 422 });
  }
  if (!datasetId) {
    return NextResponse.json({ detail: "dataset_id is required" }, { status: 422 });
  }

  const base = process.env.SQL_AGENT_URL?.replace(/\/$/, "") ?? DEFAULT_AGENT_URL;

  try {
    const upstream = await fetch(`${base}/v1/query/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        dataset_id: datasetId,
        question,
        conversation_history: conversationHistory,
        // Dropping this would silently turn a one-patient question into a cohort-wide one.
        ...(body.scope ? { scope: body.scope } : {}),
      }),
      cache: "no-store",
      // Stop in the browser drops the upstream connection too (the agent run may still finish server-side).
      signal: request.signal,
    });

    if (!upstream.ok || !upstream.body) {
      const data = await upstream.json().catch(() => ({}));
      return NextResponse.json(
        { detail: data.detail ?? "Stream failed" },
        { status: upstream.status || 502 },
      );
    }

    return new Response(upstream.body, {
      headers: {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        Connection: "keep-alive",
      },
    });
  } catch (err) {
    const message = err instanceof Error ? err.message : "Agent unreachable";
    return NextResponse.json({ detail: message }, { status: 502 });
  }
}
