import type { AnalysisResult } from "./types";

const ORIGINAL_MAX = 1_800;
const QUESTIONS_MAX = 1_200;
const ANSWER_MAX = 800;

export type TurnKind = "new" | "clarification_answer" | "follow_up";

// Words that say the person is starting over, not answering or refining.
const NEW_MARKER =
  /\b(?:(?:completely|entirely|totally|brand)\s+)?(?:new|different|separate|another|unrelated)\s+(?:question|topic|query|request)\b|\bstart (?:over|fresh|again)\b|\bforget (?:that|about that|the previous|the last)\b|\bignore (?:that|the previous|the last)\b/i;
// A message that opens like a request or a question, as opposed to a short answer such as "1 is male" or "median".
const REQUEST_START =
  /^\s*(?:please\s+|can you\s+|could you\s+)?(?:show|plot|list|give|find|compare|calculate|compute|count|draw|make|create|display|what|which|who|how|when|where|why|is|are|do|does|tell)\b/i;

/**
 * Is this message a new question, the answer to the clarification just asked, or a follow-up on the last answer?
 * Said outright ("this is a new question") or a full request while a clarification is open means a new question; a
 * short reply to an open clarification is its answer; anything else after an answer is a follow-up.
 */
export function classifyTurn(thread: AnalysisResult[], text: string): TurnKind {
  const message = text.trim();
  if (NEW_MARKER.test(message)) return "new";
  const last = thread[thread.length - 1];
  if (!last) return "new";
  if (last.clarification) {
    const words = message.split(/\s+/).filter(Boolean).length;
    return REQUEST_START.test(message) && words >= 8 ? "new" : "clarification_answer";
  }
  return "follow_up";
}

/** The question without a lead-in that only says it is new ("This is a completely new question."). */
export function withoutNewMarker(text: string): string {
  const sentences = text.trim().split(/(?<=[.!?])\s+/);
  const kept = sentences.filter((sentence) => !(NEW_MARKER.test(sentence) && sentence.split(/\s+/).length <= 10));
  return kept.length > 0 ? kept.join(" ") : text.trim();
}

/**
 * What to send to the agent for the next message. When the last reply was a clarification, the message is the user's
 * answer to it, so the agent gets the original question, the clarification it asked and the answer together. Sent alone,
 * an answer such as "male" has no data words and the agent mistakes it for a question that needs no query.
 * Any other message is sent as typed.
 */
export function questionWithClarification(thread: AnalysisResult[], answer: string): string {
  const last = thread[thread.length - 1];
  if (!last?.clarification || !last.question.trim()) return answer;
  return [
    last.question.trim().slice(0, ORIGINAL_MAX),
    `To answer that I asked: ${last.interpretation.trim().slice(0, QUESTIONS_MAX)}`,
    `My answer: ${answer.slice(0, ANSWER_MAX)}`,
    "Answer the original question above as a data question, with my answer applied.",
  ].join("\n\n");
}
