export type AgentProgressEvent = {
  message: string;
  phase: string;
};

export const PIPELINE_STEPS = [
  { id: "generate", label: "Draft" },
  { id: "verify", label: "Check" },
  { id: "execute", label: "Run" },
  { id: "visualize", label: "Chart" },
] as const;

export function pipelineStepIndex(phase: string): number {
  switch (phase) {
    case "verify":
    case "checking":
      return 1;
    case "execute":
      return 2;
    case "visualizing":
    case "finalize":
    case "done":
      return 3;
    case "start":
    case "generate":
    case "retry":
    case "info":
    default:
      return 0;
  }
}

/** Turn FastAPI workflow log lines into chat-friendly status text. */
export function friendlyAgentStatus(
  message: string,
  phase: string,
): string {
  // The backend writes its own plain-language status while the two methods run and compare.
  if (phase === "checking") return message;
  const upper = message.toUpperCase();

  if (upper.includes("WORKFLOW START")) {
    return "Got it — reviewing your question and cohort context.";
  }
  if (upper.includes("WORKFLOW COMPLETE")) {
    return "Finishing up…";
  }
  if (upper.startsWith("GENERATE START")) {
    const attempt = message.match(/attempt=(\d+)/i)?.[1];
    if (attempt && attempt !== "1") {
      return `Refining the query (attempt ${attempt})…`;
    }
    return "Writing a SQL query for your question…";
  }
  if (upper.startsWith("GENERATE END")) {
    return "Query draft ready — running safety checks…";
  }
  if (upper.startsWith("VERIFY")) {
    if (upper.includes("VALID=FALSE")) {
      return "Query needs a tweak — adjusting…";
    }
    if (upper.includes("VALID=TRUE")) {
      return "Query validated — running on your cohort…";
    }
    return "Checking syntax and table references…";
  }
  if (upper.startsWith("EXECUTE START")) {
    return "Running the query on your data…";
  }
  if (upper.startsWith("EXECUTE END")) {
    return "Processing results…";
  }
  if (upper.startsWith("RETRY")) {
    return "Trying another approach…";
  }
  if (upper.includes("CHOOSING THE BEST CHART")) {
    return "Choosing the best chart for the result…";
  }
  if (upper.includes("FINALIZE | SUCCESS")) {
    return "Summarizing findings for you…";
  }
  if (upper.includes("FINALIZE | CLARIFICATION")) {
    return "Need a bit more detail from you…";
  }
  if (upper.startsWith("FINALIZE | ERROR")) {
    return "Wrapping up…";
  }
  if (upper.includes("SQL GENERATED")) {
    return "Almost there…";
  }

  switch (phase) {
    case "generate":
    case "retry":
      return "Working on your query…";
    case "verify":
      return "Validating SQL…";
    case "execute":
      return "Querying the cohort…";
    case "visualizing":
    case "finalize":
    case "done":
      return "Preparing your answer…";
    default:
      return "Thinking…";
  }
}
