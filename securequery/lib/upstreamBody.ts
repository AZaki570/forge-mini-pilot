/** The fields the API routes forward to the agent. `fresh` passes only as a real boolean true. */
export interface QueryBody {
  question?: string;
  dataset_id?: string;
  conversation_history?: { role: string; content: string }[];
  scope?: { column?: string; id?: string };
  fresh?: unknown;
}

export function upstreamBody(
  body: QueryBody,
  question: string,
  datasetId: string,
  conversationHistory: { role: string; content: string }[],
) {
  return {
    dataset_id: datasetId,
    question,
    conversation_history: conversationHistory,
    // Dropping this would silently turn a one-patient question into a cohort-wide one.
    ...(body.scope ? { scope: body.scope } : {}),
    ...(body.fresh === true ? { fresh: true } : {}),
  };
}
