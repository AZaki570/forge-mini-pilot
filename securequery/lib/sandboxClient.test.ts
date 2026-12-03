import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchMounted, setSandboxRemount } from "./sandboxClient";

const notMounted = () => new Response(JSON.stringify({ detail: "Dataset is not mounted; upload it again and retry" }), { status: 404 });

afterEach(() => {
  setSandboxRemount(null);
  vi.unstubAllGlobals();
});

describe("fetchMounted", () => {
  it("mounts the dataset again and retries once when the server forgot it", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(notMounted()).mockResolvedValueOnce(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const remount = vi.fn().mockResolvedValue(undefined);
    setSandboxRemount(remount);
    const res = await fetchMounted("ds1", "/api/agent/sql/run", { method: "POST" });
    expect(res.status).toBe(200);
    expect(remount).toHaveBeenCalledWith("ds1");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
  it("leaves other errors alone", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "bad sql" }), { status: 404 }));
    vi.stubGlobal("fetch", fetchMock);
    const remount = vi.fn();
    setSandboxRemount(remount);
    expect((await fetchMounted("ds1", "/x")).status).toBe(404);
    expect(remount).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
