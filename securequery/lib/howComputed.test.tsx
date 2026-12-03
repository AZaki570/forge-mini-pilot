import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { HowComputed } from "@/components/HowComputed";
import { SummaryView } from "@/components/SummaryView";
import { mapAgentResultToAnalysis, type FinalResultPayload } from "./agentClient";
import { mapHowComputed } from "./howComputed";

const raw = {
  method: "form",
  checked_by: "A second method agreed.",
  summary: "Counted patients per group.",
  steps: ["Kept patients with a stay of at least three days.", "Grouped by age band."],
  columns: [{ name: "age_years", meaning: "Age at admission", level: "Patient", used_for: "age bands" }],
  assumptions: ["Missing values are not counted."],
};

function payload(extra: Partial<FinalResultPayload> = {}, how: unknown = raw): FinalResultPayload {
  return {
    status: "success",
    question: "q",
    answer: { type: "table", title: "t", summary: "s" },
    data: { columns: [{ key: "n", label: "n", data_type: "number" }], rows: [{ n: 1 }], row_count: 1, truncated: false },
    metadata: { sql: "SELECT 1", cross_check: { status: "agreed", reason: null, rounds: 1 }, how_computed: how },
    ...extra,
  };
}

describe("how_computed mapping", () => {
  it("maps the backend object to a typed one", () => {
    expect(mapHowComputed(raw)).toEqual({
      method: "form",
      checkedBy: "A second method agreed.",
      summary: "Counted patients per group.",
      steps: raw.steps,
      columns: [{ name: "age_years", meaning: "Age at admission", level: "Patient", usedFor: "age bands" }],
      assumptions: raw.assumptions,
    });
  });

  it("ignores missing, empty or malformed input", () => {
    expect(mapHowComputed(undefined)).toBeUndefined();
    expect(mapHowComputed({})).toBeUndefined();
    expect(mapHowComputed("text")).toBeUndefined();
    expect(mapHowComputed({ summary: "ok", columns: [null, { meaning: "no name" }], steps: [3, " "] })?.columns).toEqual([]);
  });

  it("attaches it to the answer and to each part, and drops it for failed answers", () => {
    const main = mapAgentResultToAnalysis({ ...payload(), parts: [payload()] }, "q");
    expect(main.howComputed?.summary).toBe("Counted patients per group.");
    expect(main.parts![0].howComputed?.method).toBe("form");
    const failed = mapAgentResultToAnalysis(
      payload({ metadata: { sql: "x", cross_check: { status: "disagreed", reason: "no", rounds: 3 }, how_computed: raw } }),
      "q",
    );
    expect(failed.howComputed).toBeUndefined();
    expect(mapAgentResultToAnalysis(payload({}, null), "q").howComputed).toBeUndefined();
  });
});

describe("HowComputed and SummaryView markup", () => {
  it("renders collapsed with aria-expanded false, and nothing when absent", () => {
    const info = mapHowComputed(raw)!;
    const html = renderToStaticMarkup(<HowComputed info={info} />);
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("How this was computed");
    expect(html).toContain("age_years");
    expect(html).toContain("Method: Computed from a structured plan.");
    expect(renderToStaticMarkup(<HowComputed info={undefined} />)).toBe("");
  });

  it("renders tiles, bars and a heat-table, and nothing for text", () => {
    const tiles = renderToStaticMarkup(<SummaryView result={{ tableColumns: ["a", "b"], tableRows: [{ a: 1, b: 2 }] }} />);
    expect(tiles).toContain("Summary view");
    expect(tiles).toContain("<dt");
    const bars = renderToStaticMarkup(
      <SummaryView result={{ tableColumns: ["g", "v"], tableRows: [{ g: "x", v: 1 }, { g: "y", v: 2 }] }} />,
    );
    expect(bars).toContain("width:50%");
    const heat = renderToStaticMarkup(
      <SummaryView
        result={{
          tableColumns: ["g", "a", "b", "c", "d"],
          tableRows: [{ g: "x", a: 1, b: 1, c: 1, d: 1 }, { g: "y", a: 2, b: 2, c: 2, d: 2 }],
        }}
      />,
    );
    expect(heat).toContain("Every value is printed");
    expect(renderToStaticMarkup(<SummaryView result={{ tableColumns: ["a"], tableRows: [{ a: "t" }] }} />)).toBe("");
  });
});
