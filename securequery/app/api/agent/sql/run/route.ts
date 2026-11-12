import { NextResponse } from "next/server";

const DEFAULT_AGENT_URL = "http://127.0.0.1:8000";

export async function POST(request: Request) {
  let body: { dataset_id?: string; sql?: string; max_rows?: number };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON body" }, { status: 400 });
  }
  const datasetId = body.dataset_id?.trim();
  const sql = body.sql?.trim();
  if (!datasetId) return NextResponse.json({ detail: "dataset_id is required" }, { status: 422 });
  if (!sql) return NextResponse.json({ detail: "sql is required" }, { status: 422 });

  const base = process.env.SQL_AGENT_URL?.replace(/\/$/, "") ?? DEFAULT_AGENT_URL;
  try {
    const upstream = await fetch(`${base}/v1/sql/run`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dataset_id: datasetId, sql, max_rows: body.max_rows }),
      cache: "no-store",
    });
    const data = await upstream.json();
    if (!upstream.ok) {
      return NextResponse.json(
        { detail: data.detail ?? "Sandbox error" },
        { status: upstream.status },
      );
    }
    return NextResponse.json(data);
  } catch (err) {
    const message = err instanceof Error ? err.message : "Agent unreachable";
    return NextResponse.json({ detail: message }, { status: 502 });
  }
}
