import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AnswerParts } from "@/components/AnswerParts";
import { mapAgentResultToAnalysis, type FinalResultPayload } from "./agentClient";
import { partHeading, partState } from "./answerParts";

function part(question: string, overrides: Partial<FinalResultPayload> = {}): FinalResultPayload {
  return {
    status: "success",
    question,
    answer: { type: "table", title: "Survivors by location" },
    data: {
      columns: [
        { key: "location", label: "Location", data_type: "string" },
        { key: "survivors_pct", label: "Survivors", data_type: "number" },
      ],
      rows: [
        { location: "Home", survivors_pct: 41.5 },
        { location: "Rehab", survivors_pct: 32.25 },
      ],
      row_count: 2,
      truncated: false,
    },
    metadata: {
      sql: "SELECT 1",
      verified: true,
      cross_check: { status: "agreed", reason: null, rounds: 1 },
    },
    ...overrides,
  };
}

const FAILED: Partial<FinalResultPayload> = {
  metadata: {
    sql: "SELECT 2",
    cross_check: {
      status: "disagreed",
      reason: "Two independent checks did not agree.",
      rounds: 3,
      explanation: "One of the two methods could not produce an answer to compare.",
    },
  },
};

describe("parts of a question", () => {
  it("passes each part through as its own analysis result and keeps the main one", () => {
    const main = mapAgentResultToAnalysis(
      { ...part("Group by ventilated days"), parts: [part("Survivors by discharge location."), part("Second part", FAILED)] },
      "full question",
    );
    expect(main.parts).toHaveLength(2);
    expect(main.parts![0].question).toBe("Survivors by discharge location.");
    expect(main.parts![0].tableRows).toHaveLength(2);
    expect(main.parts![0].crossCheck?.status).toBe("agreed");
    expect(main.tableRows).toHaveLength(2);
  });

  it("gives a part that failed its check no table, chart or number", () => {
    const main = mapAgentResultToAnalysis({ ...part("a"), parts: [part("b", FAILED)] }, "q");
    const failed = main.parts![0];
    expect(failed.tableRows).toEqual([]);
    expect(failed.tableColumns).toEqual([]);
    expect(failed.chartData).toEqual([]);
    expect(failed.compatibleCharts).toEqual([]);
    expect(partState(failed)).toBe("failed");
  });

  it("treats an errored part, or one with no check result, as failed", () => {
    const errored = mapAgentResultToAnalysis({ status: "error", question: "p", error: "boom", data: null }, "q", true);
    expect(partState(errored)).toBe("failed");
    const unchecked = mapAgentResultToAnalysis(part("p", { metadata: { sql: "SELECT 1" } }), "q", true);
    expect(partState(unchecked)).toBe("failed");
    const off = mapAgentResultToAnalysis(
      part("p", { metadata: { sql: "SELECT 1", cross_check: { status: "not_checked", category: "switched_off", reason: null, rounds: 0 } } }),
      "q",
      true,
    );
    expect(partState(off)).toBe("unchecked");
  });

  it("has no parts when the server sends none, and does not nest parts", () => {
    expect(mapAgentResultToAnalysis(part("a"), "q").parts).toBeUndefined();
    const nested = mapAgentResultToAnalysis(
      { ...part("a"), parts: [{ ...part("b"), parts: [part("c")] }] },
      "q",
    );
    expect(nested.parts).toHaveLength(1);
    expect(nested.parts![0].parts).toBeUndefined();
  });

  it("uses the first sentence of the part's question as its heading, truncated", () => {
    expect(partHeading("Survivors by location. Then more words.")).toBe("Survivors by location.");
    expect(partHeading("  ")).toBe("Part of the question");
    const long = partHeading(`${"word ".repeat(80)}end.`);
    expect(long.length).toBeLessThanOrEqual(142);
    expect(long.endsWith("…")).toBe(true);
  });
});

describe("AnswerParts", () => {
  const render = (parts: ReturnType<typeof mapAgentResultToAnalysis>[] | undefined) =>
    renderToStaticMarkup(createElement(AnswerParts, { parts, onRephrase: () => {} }));

  it("renders nothing when there are no parts", () => {
    expect(render(undefined)).toBe("");
    expect(render([])).toBe("");
  });

  it("shows a checked part's table and a failed part's reason with no numbers", () => {
    const main = mapAgentResultToAnalysis(
      { ...part("a"), parts: [part("Survivors by discharge location."), part("Mortality by group.", FAILED)] },
      "q",
    );
    const html = render(main.parts);
    expect(html).toContain("Survivors by discharge location.");
    expect(html).toContain("Checked by two independent methods");
    expect(html).toContain("41.5");
    expect(html).toContain("Mortality by group.");
    expect(html).toContain("I couldn’t verify this answer");
    expect(html).toContain("No number is shown because it did not pass its check.");
    // the failed part adds no numbers: the count equals what the checked part alone shows (table and summary view)
    expect(html.match(/41\.5/g)).toHaveLength(render([main.parts![0]]).match(/41\.5/g)!.length);
  });
});
