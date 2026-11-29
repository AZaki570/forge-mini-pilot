import { describe, expect, it } from "vitest";
import { decideImport } from "./importFlow";
import type { PrepIssue } from "./types";

const issue: PrepIssue = {
  id: "highest_lactate_mmol_l:outlier",
  column: "highest_lactate_mmol_l",
  question: "We found 1 values far from the rest. Please check them. Treat them as missing?",
  action: "set_missing",
  detail: { values: [250] },
};

describe("decideImport", () => {
  it("shows the review when the backend found something to confirm", () => {
    const decision = decideImport({ confirmation_required: true, issues: [issue] });
    expect(decision).toEqual({ mount: false, confirmationRequired: true, issues: [issue], notes: [] });
  });

  it("mounts straight away when the data is clean", () => {
    const decision = decideImport({ confirmation_required: false, issues: [] });
    expect(decision).toEqual({ mount: true, confirmationRequired: false, issues: [], notes: [] });
  });

  it("mounts after the clinician confirmed, keeping the issues for the record", () => {
    const decision = decideImport({ confirmation_required: false, issues: [issue] });
    expect(decision).toEqual({ mount: true, confirmationRequired: false, issues: [issue], notes: [] });
  });
});

describe("decideImport dictionary notes", () => {
  it("passes what the dictionary leaves unsaid through, mounted or not", () => {
    const notes = ["The dictionary does not say which column identifies a patient."];
    expect(decideImport({ dictionary_notes: notes }).notes).toEqual(notes);
    expect(decideImport({ confirmation_required: true, issues: [], dictionary_notes: notes }).notes).toEqual(notes);
    expect(decideImport({}).notes).toEqual([]);
  });
});

describe("importDatasetPair", () => {
  it("waits for the backend's data checks before mounting", async () => {
    const { readFileSync } = await import("node:fs");
    const { join } = await import("node:path");
    const provider = readFileSync(join(__dirname, "..", "context", "DatasetProvider.tsx"), "utf8");
    const body = provider.slice(provider.indexOf("const importDatasetPair"), provider.indexOf("const ask = useCallback"));
    expect(body).toContain("await syncDatasetToSqlAgent(");
    expect(body).toContain("decideImport(");
    expect(body).not.toContain("issues: [],\n      };");
  });
});
