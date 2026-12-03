import { describe, expect, it } from "vitest";
import { questionWithClarification } from "./clarification";
import type { AnalysisResult } from "./types";

const asked = { question: "average age of men by diagnosis", interpretation: "Which value means male?", clarification: true } as unknown as AnalysisResult;
const answered = { question: "x", interpretation: "ok" } as unknown as AnalysisResult;

describe("questionWithClarification", () => {
  it("pairs the original question, the clarification and the answer", () => {
    const text = questionWithClarification([answered, asked], "1 is male");
    expect(text).toContain("average age of men by diagnosis");
    expect(text).toContain("Which value means male?");
    expect(text).toContain("My answer: 1 is male");
    expect(text).toContain("data question");
  });

  it("sends any other message as typed", () => {
    expect(questionWithClarification([answered], "now only women")).toBe("now only women");
    expect(questionWithClarification([], "hello")).toBe("hello");
  });
});

import { classifyTurn, withoutNewMarker } from "./clarification";

describe("classifyTurn", () => {
  const thread = [asked];
  it("treats a stated new question as new, even right after a clarification", () => {
    const text = "This is a completely new question. Show the age distributions of the patient using an histogram please with age bin as 10 years.";
    expect(classifyTurn(thread, text)).toBe("new");
    expect(withoutNewMarker(text)).toBe("Show the age distributions of the patient using an histogram please with age bin as 10 years.");
  });
  it("treats a full request as new while a clarification is open", () => {
    expect(classifyTurn(thread, "What is the average length of stay by diagnosis category for women?")).toBe("new");
  });
  it("treats a short reply to a clarification as its answer", () => {
    expect(classifyTurn(thread, "1 is male")).toBe("clarification_answer");
    expect(classifyTurn(thread, "use the median")).toBe("clarification_answer");
  });
  it("treats a message after an answer as a follow-up", () => {
    expect(classifyTurn([answered], "now only women")).toBe("follow_up");
  });
});
