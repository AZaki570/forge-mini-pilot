import { describe, expect, it } from "vitest";
import { buildConversationHistory } from "@/context/DatasetProvider";
import type { AnalysisResult } from "./types";

function turn(question: string, sql: string): AnalysisResult {
  return { question, headline: `Answer to ${question}`, interpretation: "", sql } as unknown as AnalysisResult;
}

describe("buildConversationHistory", () => {
  it("keeps the last query in the history after several general answers push it out of the recent turns", () => {
    const thread = [
      turn("mortality by sex", "SELECT sex, 100.0 * AVG(in_hospital_death) FROM patients GROUP BY sex"),
      ...Array.from({ length: 7 }, (_, i) => turn(`what is term ${i}?`, "-- no sql returned")),
    ];
    const history = buildConversationHistory(thread);
    const text = history.map((h) => h.content).join("\n");
    expect(text).toContain("mortality by sex");
    expect(text).toContain("GROUP BY sex");
  });

  it("does not add anything when the recent turns already include a query", () => {
    const thread = [turn("a", "SELECT 1"), turn("b", "-- no sql returned")];
    expect(buildConversationHistory(thread)).toHaveLength(4);
  });
});
