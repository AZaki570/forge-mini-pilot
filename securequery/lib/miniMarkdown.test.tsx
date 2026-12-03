import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RichText } from "@/components/RichText";
import { parseBlocks, parseInline } from "./miniMarkdown";

describe("parseInline", () => {
  it("reads bold, italic and code, and leaves other text alone", () => {
    expect(parseInline("a **bold** and `code` and *soft* end")).toEqual([
      { kind: "text", text: "a " }, { kind: "bold", text: "bold" }, { kind: "text", text: " and " },
      { kind: "code", text: "code" }, { kind: "text", text: " and " }, { kind: "italic", text: "soft" }, { kind: "text", text: " end" },
    ]);
    expect(parseInline("3 * 4 = 12 and a*b")).toEqual([{ kind: "text", text: "3 * 4 = 12 and a*b" }]);
  });
  it("treats bold around code as code", () => {
    expect(parseInline("**`WITH per_patient AS (...)`**: temp table")).toEqual([
      { kind: "code", text: "WITH per_patient AS (...)" }, { kind: "text", text: ": temp table" },
    ]);
  });
});

describe("parseBlocks", () => {
  it("makes paragraphs, bullet and numbered lists, and nests an indented bullet under its item", () => {
    const blocks = parseBlocks("Intro line.\n\n1. **Step one**: does a thing.\n   * detail a\n   * detail b\n2. **Step two**.\n\n* plain bullet\n* another");
    expect(blocks.map((b) => b.type)).toEqual(["p", "ol", "ul"]);
    const ol = blocks[1] as { items: { inline: unknown[]; sub: unknown[][] }[] };
    expect(ol.items).toHaveLength(2);
    expect(ol.items[0]!.sub).toHaveLength(2);
  });
  it("turns a heading into bold text", () => {
    expect(parseBlocks("## Summary")).toEqual([{ type: "p", inline: [{ kind: "bold", text: "Summary" }] }]);
  });
});

describe("RichText", () => {
  const html = renderToStaticMarkup(createElement(RichText, { text: "1. **`per_patient`**: one row per patient.\n   * checks death\n\nIn **simple** terms: `GROUP BY` sex." }));
  it("draws bold, code and lists instead of asterisks and backticks", () => {
    expect(html).toContain("<strong");
    expect(html).toContain("<code");
    expect(html).toContain("<ol");
    expect(html).not.toContain("**");
    expect(html).not.toContain("`");
  });
  it("never inserts HTML the model wrote", () => {
    expect(renderToStaticMarkup(createElement(RichText, { text: "<img src=x onerror=alert(1)> **ok**" }))).not.toContain("<img");
  });
});

describe("tables", () => {
  const text = "Here you go:\n\n| Field | Meaning |\n| :--- | ---: |\n| `aids_hiv` | **HIV** history |\n| age | Years |\n\nDone.";
  it("parses a pipe table with its alignment and inline formatting", () => {
    const blocks = parseBlocks(text);
    expect(blocks.map((b) => b.type)).toEqual(["p", "table", "p"]);
    const table = blocks[1]!;
    if (table.type !== "table") throw new Error("not a table");
    expect(table.header).toHaveLength(2);
    expect(table.rows).toHaveLength(2);
    expect(table.align).toEqual(["left", "right"]);
    expect(table.rows[0]![0]![0]!.kind).toBe("code");
  });
  it("leaves pipes that are not a table as text", () => {
    expect(parseBlocks("| just one line |").map((b) => b.type)).toEqual(["p"]);
  });
});
