import { expect, it } from "vitest";
import { shortName } from "./axisLabel";

it("keeps short names and shortens long ones from the middle", () => {
  expect(shortName("age")).toBe("age");
  const s = shortName("max_sofa_score_first_24_hours_of_icu", 18);
  expect(s).toHaveLength(18);
  expect(s.startsWith("max_sofa_")).toBe(true);
  expect(s.endsWith("icu")).toBe(true);
  expect(s).toContain("…");
});
