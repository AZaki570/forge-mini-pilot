import type { AgentMountResponse } from "./agentClient";
import type { PrepIssue } from "./types";

/**
 * What to do with an uploaded dataset after the backend's data checks.
 * Clean data mounts straight away; anything flagged waits for the clinician to review it.
 */
export function decideImport(
  response: Pick<AgentMountResponse, "confirmation_required" | "issues"> & Pick<AgentMountResponse, "dictionary_notes">,
): { mount: boolean; confirmationRequired: boolean; issues: PrepIssue[]; notes: string[] } {
  const issues = response.issues ?? [];
  const notes = response.dictionary_notes ?? [];
  if (response.confirmation_required) {
    return { mount: false, confirmationRequired: true, issues, notes };
  }
  return { mount: true, confirmationRequired: false, issues, notes };
}
