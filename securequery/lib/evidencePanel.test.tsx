import { renderToStaticMarkup } from "react-dom/server";
import { createElement } from "react";
import { describe, expect, it } from "vitest";
import { EvidencePanel } from "@/components/EvidencePanel";

describe("EvidencePanel", () => {
  const html = renderToStaticMarkup(
    createElement(EvidencePanel, {
      items: [
        { rank: 1, sourceType: "notebook", sourceName: "06_add_BALs.ipynb", section: "BAL", excerpt: "df['x'] = 1", cited: true },
        { rank: 2, sourceType: "research_paper", sourceName: "paper.md", section: "Methods", excerpt: "Adults", cited: false },
      ],
    }),
  );
  it("lists every excerpt with its source and marks the cited ones", () => {
    expect(html).toContain("Evidence used");
    expect(html).toContain("06_add_BALs.ipynb");
    expect(html).toContain("Preparation notebook");
    expect(html).toContain("Research paper");
    expect((html.match(/Cited in the answer/g) ?? []).length).toBe(1);
  });
  it("renders nothing for no evidence", () => {
    expect(renderToStaticMarkup(createElement(EvidencePanel, { items: [] }))).toBe("");
  });
});
