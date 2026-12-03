import { describe, expect, it } from "vitest";
import { parseCsvText, parseCsvTextAsync } from "@/lib/csv";

// The original line-by-line reader, kept as the reference the fast one must agree with on ordinary files.
function oracleLine(line: string): string[] {
  const out: string[] = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i]!;
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        cur += '"';
        i++;
      } else inQuotes = !inQuotes;
    } else if (ch === "," && !inQuotes) {
      out.push(cur.trim());
      cur = "";
    } else cur += ch;
  }
  out.push(cur.trim());
  return out;
}
function oracle(text: string) {
  const lines = text.split(/\r?\n/).filter((l) => l.trim().length > 0);
  const headers = oracleLine(lines[0]!);
  const rows = lines.slice(1).map(oracleLine).map((cells) => {
    const rec: Record<string, string | number> = {};
    headers.forEach((h, i) => (rec[h] = cells[i] ?? ""));
    return rec;
  });
  const columns = headers.map((name) => {
    const vals = rows.map((r) => r[name] ?? "");
    let numeric = 0;
    let total = 0;
    for (const v of vals) {
      if (v === "") continue;
      total++;
      if (!Number.isNaN(Number(v)) && String(v).trim() !== "") numeric++;
    }
    const kind = total === 0 ? "categorical" : numeric / total >= 0.85 ? "continuous" : "categorical";
    for (const r of rows) {
      const v = r[name]!;
      r[name] = kind === "continuous" ? (v === "" ? "" : Number.isNaN(Number(v)) ? "" : Number(v)) : String(v);
    }
    return { name, kind };
  });
  return { rows, columns };
}

const FIXTURES: Record<string, string> = {
  plain: "id,age,sex,bmi\nP1,50,F,22.5\nP2,61,M,31\nP3,47,F,\n",
  crlf: "id,age\r\nP1,50\r\nP2,61\r\n",
  blankLines: "id,age\n\nP1,50\n   \nP2,61\n\n",
  whitespace: "id , age\n P1 ,  50 \nP2,61\n",
  shortAndLongRows: "a,b,c\n1,2\n1,2,3,4\n",
  mixed: "x,y\n1,a\n2,b\n3,c\n4,d\n5,e\n6,f\n7,8\n",
  mostlyNumeric: "x\n1\n2\n3\n4\n5\n6\n7\nabc\n",
  allBlankColumn: "a,b\n1,\n2,\n",
  quotedSeparator: 'name,note\n"Smith, J","hello"\n"Doe, A",""\n',
  quotedQuotes: 'a,b\n"say ""hi""",2\n',
  negativesAndDecimals: "v\n-1.5\n2e3\n0\n.5\n",
};

describe("fast CSV reader agrees with the original on ordinary files", () => {
  for (const [name, text] of Object.entries(FIXTURES)) {
    it(name, () => {
      const got = parseCsvText(text, "f.csv");
      const want = oracle(text);
      expect(got.columns).toEqual(want.columns);
      expect(got.rows).toEqual(want.rows);
    });
  }
});

describe("fast CSV reader", () => {
  it("keeps blank numeric cells blank, never 0", () => {
    const d = parseCsvText("v\n1\n\n3\n", "f.csv");
    expect(d.columns[0]!.kind).toBe("continuous");
    expect(d.rows.map((r) => r.v)).toEqual([1, 3]); // the blank line is skipped; use a blank cell instead:
    expect(parseCsvText("a,v\nx,1\ny,\nz,3\n", "f.csv").rows.map((r) => r.v)).toEqual([1, "", 3]);
  });
  it("reads a quoted cell that contains a line break", () => {
    const d = parseCsvText('id,note\n1,"line one\nline two"\n2,ok\n', "f.csv");
    expect(d.rows).toEqual([{ id: 1, note: "line one\nline two" }, { id: 2, note: "ok" }]);
  });
  it("rejects a file with no data rows", () => {
    expect(() => parseCsvText("a,b\n", "f.csv")).toThrow(/header and at least one data row/);
    expect(() => parseCsvText("", "f.csv")).toThrow();
  });
  it("names the dataset from the file name and strips .csv", () => {
    expect(parseCsvText("a\n1\n", "cohort.csv").name).toBe("cohort");
  });
  it("the async reader gives the same result and reports growing progress ending at 1", async () => {
    const big = "id,v\n" + Array.from({ length: 45_000 }, (_, i) => `P${i},${i}`).join("\n") + "\n";
    const seen: number[] = [];
    const async = await parseCsvTextAsync(big, "big.csv", (p) => seen.push(p));
    const sync = parseCsvText(big, "big.csv");
    expect(async.rows).toEqual(sync.rows);
    expect(async.columns).toEqual(sync.columns);
    expect(seen.length).toBeGreaterThan(3);
    expect(seen[seen.length - 1]).toBe(1);
    expect([...seen].sort((a, b) => a - b)).toEqual(seen);
  });
});
