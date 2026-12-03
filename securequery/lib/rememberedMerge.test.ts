import { describe, expect, it } from "vitest";
import { mergeHydrated, replaceDataset } from "@/lib/rememberedMerge";
import type { Dataset } from "@/lib/types";

const ds = (id: string, file = `${id}.csv`, remember?: boolean): Dataset => ({
  id,
  name: id,
  fileName: file,
  dictionaryFileName: "dict.csv",
  dictionary: [],
  rows: [],
  columns: [],
  mountedAt: "",
  remember,
});

describe("replaceDataset", () => {
  it("re-importing a remembered file stays remembered and reports the old id", () => {
    const { datasets, droppedIds } = replaceDataset([ds("a", "x.csv", true)], ds("b", "x.csv"));
    expect(datasets.map((d) => [d.id, d.remember])).toEqual([["b", true]]);
    expect(droppedIds).toEqual(["a"]);
  });
  it("a fresh import with a different file pair is kept alongside", () => {
    const { datasets, droppedIds } = replaceDataset([ds("a", "x.csv", true)], ds("b", "y.csv"));
    expect(datasets).toHaveLength(2);
    expect(droppedIds).toEqual([]);
    expect(datasets[1].remember).toBe(false);
  });
  it("an explicit choice on the incoming copy wins", () => {
    const { datasets } = replaceDataset([ds("a", "x.csv", true)], ds("a", "x.csv", false));
    expect(datasets[0].remember).toBe(false);
  });
});

describe("mergeHydrated", () => {
  it("never resurrects a remembered copy over a newer session copy of the same import", () => {
    const { datasets, staleRememberedIds } = mergeHydrated([ds("b", "x.csv")], [ds("a", "x.csv", true)]);
    expect(datasets.map((d) => d.id)).toEqual(["b"]);
    expect(staleRememberedIds).toEqual(["a"]);
  });
  it("keeps same-id remembered rows out when the session has them (no duplicate)", () => {
    const { datasets, staleRememberedIds } = mergeHydrated([ds("a")], [ds("a", "a.csv", true)]);
    expect(datasets).toHaveLength(1);
    expect(staleRememberedIds).toEqual([]);
  });
  it("combines unrelated session and remembered datasets", () => {
    const { datasets } = mergeHydrated([ds("s")], [ds("r", "r.csv", true)]);
    expect(datasets.map((d) => [d.id, d.remember])).toEqual([["r", true], ["s", false]]);
  });
});
