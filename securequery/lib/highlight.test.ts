import { describe, expect, it } from "vitest";
import { CODE_THEMES, themeById, tokenColor } from "./codeThemes";
import { highlightPython, highlightSql, type HlLine } from "./highlight";

const text = (lines: HlLine[]) => lines.map((l) => l.map((t) => t.text).join("")).join("\n");
const classOf = (lines: HlLine[], word: string) => lines.flat().find((t) => t.text === word)?.cls;

describe("highlighting never changes the text", () => {
  const python = `import pandas as pd\nX = 'it\\'s'  # note\ndf = pd.DataFrame([{'a': 1.5e3}])\ns = """multi\nline"""\nprint(f"{X!r}")`;
  it("python", () => expect(text(highlightPython(python))).toBe(python));
  it("sql", () => {
    const sql = `SELECT "Age Group", COUNT(*) AS n -- c\nFROM patients\nWHERE name = 'O''Brien' AND x->>'k' IS NOT NULL;`;
    expect(text(highlightSql(sql))).toBe(sql);
  });
});

describe("classification", () => {
  it("colours python tokens", () => {
    const l = highlightPython("import os\nx = len('a') + 3  # hi");
    expect(classOf(l, "import")).toBe("control");
    expect(classOf(l, "len")).toBe("function");
    expect(classOf(l, "'a'")).toBe("string");
    expect(classOf(l, "3")).toBe("number");
    expect(classOf(l, "# hi")).toBe("comment");
  });
  it("colours sql tokens", () => {
    const l = highlightSql("select count(*) from patients where age > 3");
    expect(classOf(l, "select")).toBe("keyword");
    expect(classOf(l, "count")).toBe("function");
    expect(classOf(l, "patients")).toBe("variable");
    expect(classOf(l, "3")).toBe("number");
  });
  it("uses distinct IDE-style colours for keyword, control, type, constant and function", () => {
    const sql = highlightSql("SELECT CAST(a AS INTEGER), CASE WHEN b IS NULL THEN 1 END FROM t");
    expect(classOf(sql, "SELECT")).toBe("keyword");
    expect(classOf(sql, "CASE")).toBe("control");
    expect(classOf(sql, "INTEGER")).toBe("type");
    expect(classOf(sql, "NULL")).toBe("constant");
    expect(classOf(sql, "CAST")).toBe("function");
    const py = highlightPython("class Foo:\n    def run(self):\n        return None if x else pd.DataFrame()");
    expect(classOf(py, "class")).toBe("keyword");
    expect(classOf(py, "Foo")).toBe("type");
    expect(classOf(py, "def")).toBe("keyword");
    expect(classOf(py, "run")).toBe("function");
    expect(classOf(py, "self")).toBe("constant");
    expect(classOf(py, "None")).toBe("constant");
    expect(classOf(py, "return")).toBe("control");
    expect(classOf(py, "DataFrame")).toBe("type");
    for (const theme of CODE_THEMES) {
      const used = new Set(["keyword", "control", "function", "type", "constant", "string", "number", "comment", "variable"].map((c) => tokenColor(theme, c as never)));
      expect(used.size, theme.label).toBeGreaterThanOrEqual(6);
    }
  });
});

describe("themes", () => {
  it("has the requested list and falls back to Dark+", () => {
    expect(CODE_THEMES.map((t) => t.label)).toEqual(["Dark+", "GitHub Light"]);
    expect(themeById("nope").id).toBe("dark-plus");
    expect(new Set(CODE_THEMES.map((t) => t.id)).size).toBe(2);
  });

  it("keeps code legible: every token colour differs from the background", () => {
    for (const theme of CODE_THEMES) {
      for (const [cls, color] of Object.entries(theme.colors)) {
        expect(color.toLowerCase(), `${theme.label} ${cls}`).not.toBe(theme.background.toLowerCase());
      }
    }
  });
});
