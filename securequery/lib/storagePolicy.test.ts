import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
});

describe("browser storage policy", () => {
  it("allows storage by default", async () => {
    const policy = await import("./storagePolicy");
    expect(policy.BROWSER_STORAGE_ALLOWED).toBe(true);
  });

  it("keeps text in memory only when the build turns storage off", async () => {
    vi.stubEnv("NEXT_PUBLIC_SECUREQUERY_BROWSER_STORAGE", "off");
    const touched: string[] = [];
    const trap = { getItem: () => (touched.push("get"), null), setItem: () => touched.push("set"), removeItem: () => touched.push("remove") };
    vi.stubGlobal("window", { sessionStorage: trap, localStorage: trap });
    const { BROWSER_STORAGE_ALLOWED, tabStore, deviceStore } = await import("./storagePolicy");
    expect(BROWSER_STORAGE_ALLOWED).toBe(false);
    tabStore.set("a", "SELECT 1");
    deviceStore.set("b", "history");
    expect(tabStore.get("a")).toBe("SELECT 1");
    expect(deviceStore.get("b")).toBe("history");
    tabStore.remove("a");
    expect(tabStore.get("a")).toBeNull();
    expect(touched).toEqual([]);
    vi.unstubAllGlobals();
  });
});
