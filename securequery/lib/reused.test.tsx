import { renderToStaticMarkup } from "react-dom/server";
import { createElement } from "react";
import { describe, expect, it } from "vitest";
import { ReusedNote } from "@/components/ReusedNote";
import { mapReused, reusedLine } from "./reused";
import { upstreamBody } from "./upstreamBody";

describe("mapReused", () => {
  it("reads the backend shape and drops malformed input", () => {
    expect(mapReused({ at: "2026-11-28T15:14:00Z", calls_saved: 9, tokens_saved: 12400 })).toEqual({
      at: "2026-11-28T15:14:00Z", callsSaved: 9, tokensSaved: 12400,
    });
    expect(mapReused({ at: "2026-11-28T15:14:00Z" })).toEqual({ at: "2026-11-28T15:14:00Z", callsSaved: null, tokensSaved: null });
    expect(mapReused({ at: "not a date" })).toBeUndefined();
    expect(mapReused(undefined)).toBeUndefined();
    expect(mapReused("x")).toBeUndefined();
  });
  it("ignores zero or negative savings", () => {
    expect(mapReused({ at: "2026-11-28T15:14:00Z", calls_saved: 0, tokens_saved: -3 })?.tokensSaved).toBeNull();
  });
});

describe("reusedLine", () => {
  it("prefers tokens, then calls, and shows nothing extra when unknown", () => {
    const at = "2026-11-28T15:14:00Z";
    expect(reusedLine({ at, callsSaved: 9, tokensSaved: 12400 })).toContain("about 12,400 tokens saved");
    expect(reusedLine({ at, callsSaved: 9, tokensSaved: null })).toContain("about 9 model calls saved");
    expect(reusedLine({ at, callsSaved: null, tokensSaved: null })).not.toContain("saved");
    expect(reusedLine({ at, callsSaved: null, tokensSaved: null })).toMatch(/^Reused a verified answer from /);
  });
});

describe("ReusedNote", () => {
  it("renders the line and an accessible Re-run button", () => {
    const html = renderToStaticMarkup(
      createElement(ReusedNote, { reused: { at: "2026-11-28T15:14:00Z", callsSaved: null, tokensSaved: 500 }, onRerun: () => {} }),
    );
    expect(html).toContain("Reused a verified answer from");
    expect(html).toContain('aria-label="Re-run this question for a fresh answer"');
  });
});

describe("upstreamBody", () => {
  const history = [{ role: "user", content: "q" }];
  it("forwards fresh only as a boolean true", () => {
    expect(upstreamBody({ fresh: true }, "q", "d", history)).toMatchObject({ fresh: true });
    expect(upstreamBody({ fresh: "true" }, "q", "d", history)).not.toHaveProperty("fresh");
    expect(upstreamBody({ fresh: 1 }, "q", "d", history)).not.toHaveProperty("fresh");
    expect(upstreamBody({}, "q", "d", history)).not.toHaveProperty("fresh");
  });
  it("keeps the patient scope", () => {
    expect(upstreamBody({ scope: { column: "c", id: "1" } }, "q", "d", history)).toMatchObject({ scope: { column: "c", id: "1" } });
  });
});
