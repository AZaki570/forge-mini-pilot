import { describe, expect, it, vi } from "vitest";
import { isCached, warmUp } from "./heavyCompute";
import type { Dataset } from "./types";

describe("warmUp", () => {
  it("prepares a dataset once and marks it ready for the page's gate", () => {
    const dataset = { rows: [], columns: [] } as unknown as Dataset;
    const prepare = vi.fn();
    warmUp("some-page", dataset, prepare);
    warmUp("some-page", dataset, prepare);
    expect(prepare).toHaveBeenCalledTimes(1);
    expect(isCached("some-page:gate", dataset)).toBe(true);
  });
});
