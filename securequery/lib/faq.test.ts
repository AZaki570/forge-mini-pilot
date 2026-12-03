import { describe, expect, it } from "vitest";
import { FAQ, FAQ_CATEGORIES, matchFaq } from "@/lib/faq";

describe("matchFaq", () => {
  it("matches a free-text question to the closest entry", () => {
    expect(matchFaq("is my patient data sent to the AI?")?.id).toBe("model-sees");
    expect(matchFaq("how do I upload a csv file")?.id).toBe("import");
  });
  it("returns null when nothing relates", () => {
    expect(matchFaq("what is the weather")).toBeNull();
    expect(matchFaq("")).toBeNull();
  });
  it("puts every entry in a known category", () => {
    for (const entry of FAQ) expect(FAQ_CATEGORIES).toContain(entry.category);
  });
  it("has unique ids", () => {
    expect(new Set(FAQ.map((f) => f.id)).size).toBe(FAQ.length);
  });
});
