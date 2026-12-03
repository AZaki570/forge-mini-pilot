import { describe, expect, it } from "vitest";
import { dedupeAgainst, uniqueSentences } from "./agentClient";
import { formatValue, prettyLabel } from "./formatValue";

describe("formatValue", () => {
  it("trims long decimals and groups whole numbers", () => {
    expect(formatValue(0.02955017428708074)).toBe("0.0296");
    expect(formatValue(1234567)).toBe("1,234,567");
    expect(formatValue(52.4567)).toBe("52.46");
    expect(formatValue(0.0000123)).toBe("0.000012");
    expect(formatValue(null)).toBe("—");
    expect(formatValue("Female")).toBe("Female");
  });
  it("handles edge cases", () => {
    expect(formatValue(NaN)).toBe("—");
    expect(formatValue(-0)).toBe("0");
    expect(formatValue(-1234.5678)).toBe("-1,234.57");
    expect(formatValue(-0.0000123)).toBe("-0.000012");
    expect(formatValue(Infinity)).toBe("∞");
    expect(formatValue(0)).toBe("0");
  });
  it("makes column names readable", () => {
    expect(prettyLabel("avg_age_years")).toBe("Avg age years");
    expect(prettyLabel("corr(age_years, bmi)")).toBe("corr(age_years, bmi)");
  });
});

describe("repeated text", () => {
  it("drops sentences that repeat", () => {
    const a = "Correlation between age and BMI.";
    expect(uniqueSentences([a, a, "Positive means both rise."])).toBe(`${a} Positive means both rise.`);
  });
  it("drops assumptions that restate the summary", () => {
    const summary = "This query calculates the correlation between age and BMI.";
    expect(dedupeAgainst([summary, "BMI is at admission."], summary)).toEqual(["BMI is at admission."]);
  });
});
