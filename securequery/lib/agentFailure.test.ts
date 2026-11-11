import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

describe("asking a question", () => {
  it("never imports the local calculator into the ask path", () => {
    // An unchecked local answer must never stand in for a checked one.
    const provider = readFileSync(join(__dirname, "..", "context", "DatasetProvider.tsx"), "utf8");
    expect(provider).not.toContain("runDeterministicQuery(");
    expect(provider).toContain("agentUnavailableResult(");
  });
});
