import type { AgentMountResponse } from "./agentClient";
import type { PrepIssue } from "./types";

/**
 * What to do with an uploaded dataset after the backend's data checks.
 * Clean data mounts straight away; anything flagged waits for the clinician to review it.
 */
export function decideImport(
  response: Pick<AgentMountResponse, "confirmation_required" | "issues">,
): { mount: boolean; confirmationRequired: boolean; issues: PrepIssue[] } {
  const issues = response.issues ?? [];
  if (response.confirmation_required) {
    return { mount: false, confirmationRequired: true, issues };
  }
  return { mount: true, confirmationRequired: false, issues };
}
