import { describe, expect, it } from "vitest";
import { suggestQuestions } from "./suggestedQuestions";

describe("suggestQuestions", () => {
  it("builds questions from column kinds and skips id-like columns", () => {
    const out = suggestQuestions({
      columns: [
        { name: "patient_id", kind: "categorical" },
        { name: "sex", kind: "categorical" },
        { name: "bmi", kind: "continuous" },
        { name: "age_years", kind: "continuous" },
      ],
    });
    expect(out[0]).toBe("What is the average bmi by sex?");
    expect(out.join(" ")).not.toContain("patient id");
    expect(out.length).toBeLessThanOrEqual(5);
  });

  it("returns nothing when there is no usable measure or grouping", () => {
    expect(suggestQuestions({ columns: [{ name: "id", kind: "categorical" }] })).toEqual([]);
  });
});
