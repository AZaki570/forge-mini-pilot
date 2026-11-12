import { SQL_KEYWORDS } from "./sqlFormat";

/**
 * Token classes shared by every code surface (generated SQL, Python scripts, the SQL sandbox
 * editor). Colours come from the selected theme in `codeThemes.ts`.
 */
export type HlClass =
  | "keyword" // SELECT, def, class
  | "control" // AND, CASE, if, return, import
  | "function"
  | "type" // INTEGER, VARCHAR, class names
  | "constant" // NULL, TRUE, True, None
  | "string"
  | "number"
  | "comment"
  | "variable" // identifiers, columns, names
  | "operator"
  | "plain";
export interface HlToken {
  text: string;
  cls: HlClass;
}
export type HlLine = HlToken[];

/** Walks `text` with a global regex, keeps the characters between matches, and splits the result into lines. */
function lex(text: string, re: RegExp, classify: (m: RegExpExecArray, next: string) => HlClass): HlLine[] {
  const lines: HlLine[] = [[]];
  const push = (chunk: string, cls: HlClass) => {
    const parts = chunk.split("\n");
    parts.forEach((part, i) => {
      if (i > 0) lines.push([]);
      if (part) lines[lines.length - 1]!.push({ text: part, cls });
    });
  };
  re.lastIndex = 0;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) push(text.slice(last, m.index), "plain");
    push(m[0], classify(m, text.slice(m.index + m[0].length, m.index + m[0].length + 1)));
    last = m.index + m[0].length;
    if (m[0].length === 0) re.lastIndex++;
  }
  if (last < text.length) push(text.slice(last), "plain");
  return lines;
}

/** Reserved words that are written like function calls. */
const SQL_CALLABLE = new Set(["CAST", "FILTER", "OVER"]);
const SQL_CONSTANTS = new Set(["NULL", "TRUE", "FALSE"]);
const SQL_CONTROL = new Set("AND OR NOT IN IS LIKE ILIKE BETWEEN EXISTS CASE WHEN THEN ELSE END ANY SOME".split(" "));
const SQL_TYPES = new Set(
  "INTEGER INT BIGINT SMALLINT TINYINT HUGEINT DOUBLE FLOAT REAL DECIMAL NUMERIC VARCHAR CHAR TEXT STRING BOOLEAN BOOL DATE TIMESTAMP TIMESTAMPTZ TIME INTERVAL BLOB JSON UUID".split(" "),
);

const SQL_RE = new RegExp(
  [
    String.raw`(--[^\n]*|\/\*[\s\S]*?\*\/)`,
    String.raw`([EeXxBb]?'(?:[^']|'')*')`,
    String.raw`("(?:[^"]|"")*")`,
    String.raw`(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)`,
    String.raw`([\p{L}_$][\p{L}\p{N}_$]*(?:\.[\p{L}_*][\p{L}\p{N}_$]*)*)`,
    String.raw`(::|[<>=!~^&|@#?:+\-*\/%]+|[(),;.])`,
  ].join("|"),
  "gu",
);

export function highlightSql(text: string): HlLine[] {
  return lex(text, SQL_RE, (m, next) => {
    if (m[1]) return "comment";
    if (m[2]) return "string";
    if (m[3]) return "variable";
    if (m[4]) return "number";
    if (m[5]) {
      const up = m[5].toUpperCase();
      if (!m[5].includes(".")) {
        if (next === "(" && SQL_CALLABLE.has(up)) return "function";
        if (SQL_CONSTANTS.has(up)) return "constant";
        if (SQL_TYPES.has(up) && next !== "(") return "type";
        if (SQL_CONTROL.has(up)) return "control";
        if (SQL_KEYWORDS.has(up)) return "keyword";
      }
      return next === "(" ? "function" : "variable";
    }
    return "operator";
  });
}

const PY_CONTROL = new Set(
  "and as assert async await break continue del elif else except finally for from if import in is not or pass raise return try while with yield".split(" "),
);
const PY_KEYWORDS = new Set("class def global lambda nonlocal".split(" "));
const PY_CONSTANTS = new Set(["True", "False", "None", "self", "cls"]);
const PY_BUILTIN_TYPES = new Set("int float str bool list dict set tuple bytes object type range".split(" "));

const PY_RE = new RegExp(
  [
    String.raw`(#[^\n]*)`,
    String.raw`([rRbBfFuU]{0,2}(?:"""[\s\S]*?"""|'''[\s\S]*?'''))`,
    String.raw`([rRbBfFuU]{0,2}(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'))`,
    String.raw`(\b\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?\b|\b0x[0-9a-fA-F]+\b)`,
    String.raw`([A-Za-z_]\w*)`,
    String.raw`([()\[\]{},:;.=+\-*\/%<>!&|^~@]+)`,
  ].join("|"),
  "g",
);

export function highlightPython(text: string): HlLine[] {
  let afterClass = false;
  return lex(text, PY_RE, (m, next) => {
    if (m[1]) return "comment";
    if (m[2] || m[3]) return "string";
    if (m[4]) return "number";
    if (m[5]) {
      const w = m[5];
      const wasClass = afterClass;
      afterClass = w === "class";
      if (PY_CONSTANTS.has(w)) return "constant";
      if (PY_CONTROL.has(w)) return "control";
      if (PY_KEYWORDS.has(w)) return "keyword";
      if (wasClass || PY_BUILTIN_TYPES.has(w) || /^[A-Z][a-z]+[A-Za-z0-9]*$/.test(w)) return "type";
      return next === "(" ? "function" : "variable";
    }
    return "operator";
  });
}
