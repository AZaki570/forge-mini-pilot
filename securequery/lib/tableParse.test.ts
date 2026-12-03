import { describe, expect, it } from "vitest";
import { detectDelimiter, parseDelimited, readTable } from "@/lib/tableParse";

describe("parseDelimited", () => {
  it("keeps separators and newlines inside quotes and unescapes doubled quotes", () => {
    const rows = parseDelimited('a,b\n"x, y","line1\nline2"\n"say ""hi""",z\n', ",");
    expect(rows).toEqual([["a", "b"], ["x, y", "line1\nline2"], ['say "hi"', "z"]]);
  });
  it("handles CRLF and a missing final newline", () => {
    expect(parseDelimited("a,b\r\n1,2", ",")).toEqual([["a", "b"], ["1", "2"]]);
  });
});

describe("detectDelimiter", () => {
  it("finds semicolon, tab and pipe, and keeps the comma", () => {
    expect(detectDelimiter("a;b;c\n1;2;3\n4;5;6")).toBe(";");
    expect(detectDelimiter("a\tb\tc\n1\t2\t3\n4\t5\t6")).toBe("\t");
    expect(detectDelimiter("a|b|c\n1|2|3\n4|5|6")).toBe("|");
    expect(detectDelimiter("a,b,c\n1,2,3\n4,5,6")).toBe(",");
  });
  it("ignores decimal commas in a semicolon file", () => {
    expect(detectDelimiter("name;weight\nx;70,5\ny;80,2\nz;65,0")).toBe(";");
  });
});

describe("readTable", () => {
  it("skips title lines above the header and strips a BOM", () => {
    const t = readTable("﻿Data dictionary\n\nid,age,sex\n1,50,F\n2,60,M\n");
    expect(t.headers).toEqual(["id", "age", "sex"]);
    expect(t.rows).toEqual([["1", "50", "F"], ["2", "60", "M"]]);
    expect(t.warnings.join(" ")).toContain("Skipped");
  });
  it("names blank headers and de-duplicates repeats case-insensitively", () => {
    const t = readTable("Age,age,,Sex\n1,2,3,4\n");
    expect(t.headers).toEqual(["Age", "age_2", "column_3", "Sex"]);
  });
  it("pads short rows and trims long ones to the header width", () => {
    expect(readTable("a,b,c\n1,2\n1,2,3,4\n").rows).toEqual([["1", "2", ""], ["1", "2", "3"]]);
  });
  it("rejects a file with no data", () => {
    expect(() => readTable("a,b,c\n")).toThrow();
  });
});
