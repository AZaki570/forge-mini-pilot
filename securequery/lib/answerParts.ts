import type { AnalysisResult } from "./types";

export type PartState = "agreed" | "unchecked" | "failed";

/**
 * Whether a part's numbers may be shown. Only an answer both checks agreed on, or one from a server with
 * cross-checking switched off (labelled as such), shows data; everything else, including an error or a part
 * with no check result at all, shows no number.
 */
export function partState(part: AnalysisResult): PartState {
  const check = part.crossCheck;
  if (check?.status === "agreed") return "agreed";
  if (check?.category === "switched_off") return "unchecked";
  return "failed";
}

const MAX_HEADING = 140;

/** The part's question as a short heading: its first sentence, cut at a word boundary. */
export function partHeading(question: string): string {
  const text = (question ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "Part of the question";
  const first = text.match(/^.*?[.?!](?=\s|$)/)?.[0] ?? text;
  if (first.length <= MAX_HEADING) return first;
  const cut = first.slice(0, MAX_HEADING);
  return `${cut.slice(0, Math.max(cut.lastIndexOf(" "), 40)).trimEnd()}…`;
}
