import { StringStream } from "@codemirror/language";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { pythonParser } from "./pythonSandboxHighlight";
import {
  loadMode,
  loadPythonText,
  pythonErrorTitle,
  pythonRequestMessage,
  pythonRunToSandboxRun,
  pythonSummary,
  saveMode,
  savePythonText,
  starterPython,
  type PythonRun,
} from "./pythonSandbox";

const run = (over: Partial<PythonRun> = {}): PythonRun => ({
  status: "success",
  stdout: "",
  stdout_truncated: false,
  columns: ["a"],
  rows: [{ a: 1 }],
  row_count: 1,
  total_rows: 1,
  truncated: false,
  columns_truncated: false,
  elapsed_ms: 12,
  ...over,
});

function tokens(lines: string[]): [string, string | null][] {
  const state = pythonParser.startState!(2);
  const out: [string, string | null][] = [];
  for (const line of lines) {
    const stream = new StringStream(line, 2, 2);
    while (!stream.eol()) {
      const start = stream.pos;
      const type = pythonParser.token(stream, state);
      if (stream.pos === start) throw new Error("tokenizer made no progress");
      if (type) out.push([line.slice(start, stream.pos), type]);
    }
  }
  return out;
}

describe("pythonErrorTitle", () => {
  it("names the stage and the line", () => {
    expect(pythonErrorTitle({ stage: "validation", line: 3 })).toBe("Not allowed · line 3");
    expect(pythonErrorTitle({ stage: "execution", line: 7 })).toBe("Python error · line 7");
    expect(pythonErrorTitle({ stage: "execution", line: null })).toBe("Python error");
    expect(pythonErrorTitle({ stage: "limit", line: null })).toBe("Stopped by a limit");
  });
});

describe("pythonSummary", () => {
  it("summarises rows, figure and time", () => {
    expect(pythonSummary(run(), false)).toBe("1 row · 12 ms");
    expect(pythonSummary(run({ row_count: 1000, total_rows: 5000, truncated: true }), false)).toBe("first 1,000 of 5,000 rows · 12 ms");
    expect(pythonSummary(run({ total_rows: 0, row_count: 0, rows: [], image: "data:image/png;base64,AA" }), false)).toBe("1 figure · 12 ms");
  });
  it("is empty for errors and idle, and says Running", () => {
    expect(pythonSummary(null, false)).toBe("");
    expect(pythonSummary(run({ status: "error" }), false)).toBe("");
    expect(pythonSummary(null, true)).toBe("Running…");
  });
});

describe("pythonRequestMessage", () => {
  it("maps busy, disabled and missing dataset", () => {
    expect(pythonRequestMessage(429, "x")).toMatch(/in progress/);
    expect(pythonRequestMessage(404, "Python mode is disabled on this server")).toMatch(/turned off/);
    expect(pythonRequestMessage(404, "Dataset is not mounted")).toMatch(/Re-import/);
    expect(pythonRequestMessage(500, "boom")).toBe("boom");
  });
});

describe("pythonRunToSandboxRun", () => {
  it("adapts a run for the shared result table", () => {
    const adapted = pythonRunToSandboxRun(run({ truncated: true }));
    expect(adapted).toMatchObject({ status: "success", columns: ["a"], row_count: 1, truncated: true, elapsed_ms: 12 });
  });
});

describe("remembered state", () => {
  beforeEach(() => {
    const store = new Map<string, string>();
    vi.stubGlobal("window", {
      sessionStorage: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => void store.set(k, v),
      },
    });
  });
  it("keeps mode and code per cohort", () => {
    expect(loadMode("a")).toBe("sql");
    saveMode("a", "python");
    savePythonText("a", "x = 1");
    expect(loadMode("a")).toBe("python");
    expect(loadMode("b")).toBe("sql");
    expect(loadPythonText("a")).toBe("x = 1");
    expect(loadPythonText("b")).toBeNull();
  });
  it("starter code only uses allowed constructs", () => {
    expect(starterPython()).toContain("result =");
    expect(starterPython()).not.toMatch(/\bimport (os|sys)\b/);
  });
});

describe("pythonParser", () => {
  it("highlights keywords, strings, numbers, comments and provided names", () => {
    const t = tokens(["import pandas as pd  # note", "x = 'a' + 3.5", "result = patients"]);
    expect(t).toContainEqual(["import", "keyword"]);
    expect(t).toContainEqual(["as", "keyword"]);
    expect(t).toContainEqual(["# note", "comment"]);
    expect(t).toContainEqual(["'a'", "string"]);
    expect(t).toContainEqual(["3.5", "number"]);
    expect(t).toContainEqual(["patients", "variableName.special"]);
  });
  it("carries triple-quoted strings across lines", () => {
    const t = tokens(['s = """first', "import os", 'end"""', "y = 1"]);
    expect(t.filter(([, k]) => k === "keyword")).toHaveLength(0);
    expect(t).toContainEqual(["1", "number"]);
  });
  it("always makes progress on odd input", () => {
    expect(() => tokens(["$ ? ` \\ 'unterminated", "é = 1"])).not.toThrow();
  });
});
