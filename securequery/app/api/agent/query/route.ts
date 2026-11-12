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
    const upstream = await fetch(`${base}/v1/query`, {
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
    });

    const data = await upstream.json();
    if (!upstream.ok) {
      return NextResponse.json(
        { detail: data.detail ?? "SQL agent error" },
        { status: upstream.status },
      );
    }
    return NextResponse.json(data);
  } catch (err) {
    const message =
      err instanceof Error ? err.message : "Failed to reach SQL agent";
    return NextResponse.json(
      {
        detail: `${message}. Start the API with: PYTHONPATH=backend uv run uvicorn api.main:app --port 8000`,
      },
      { status: 502 },
    );
  }
}
