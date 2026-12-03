import { describe, expect, it } from "vitest";
import { binPosition, isFrequencyTable, quartileMarks, shareText, sortedBins } from "./histogram";

const bins = [
  { age: "30-40", n: 10 },
  { age: "20-30", n: 10 },
  { age: "40-50", n: 20 },
  { age: "50-60", n: 5 },
  { age: "60-70", n: 5 },
];

describe("histogram helpers", () => {
  it("places a range bin at its middle", () => {
    expect(binPosition("20-30")).toBe(25);
    expect(binPosition(62)).toBe(62);
    expect(binPosition("Male")).toBeNull();
  });
  it("needs five or more number-like bins with counts", () => {
    expect(isFrequencyTable(bins, "age", "n")).toBe(true);
    expect(isFrequencyTable(bins.slice(0, 4), "age", "n")).toBe(false);
    expect(isFrequencyTable([...bins.slice(0, 4), { age: "Male", n: 1 }], "age", "n")).toBe(false);
  });
  it("marks the bins that hold Q1, the median and Q3", () => {
    const sorted = sortedBins(bins, "age");
    expect(sorted.map((r) => r.age)).toEqual(["20-30", "30-40", "40-50", "50-60", "60-70"]);
    expect(quartileMarks(sorted, "age", "n").map((m) => [m.name, m.at])).toEqual([
      ["Q1", "30-40"],
      ["Median", "40-50"],
      ["Q3", "40-50"],
    ]);
  });
  it("writes a count with its share", () => {
    expect(shareText(420, 700)).toBe("420 (60%)");
    expect(shareText(24, 704)).toBe("24 (3.4%)");
    expect(shareText(null, 10)).toBe("");
  });
});
