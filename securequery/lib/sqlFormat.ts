export type SqlTokenType = "keyword" | "function" | "string" | "number" | "comment" | "ident" | "punct" | "other";

export interface SqlToken {
  text: string;
  type: SqlTokenType;
}

/** One output line: indent depth (in 2-space steps) and its tokens. Blank lines have no tokens. */
export interface SqlLine {
  indent: number;
  tokens: SqlToken[];
}

export const SQL_KEYWORDS = new Set(
  `SELECT FROM WHERE GROUP BY ORDER HAVING LIMIT OFFSET UNION ALL INTERSECT EXCEPT WITH AS ON JOIN INNER LEFT RIGHT FULL OUTER CROSS
  AND OR NOT IN IS NULL LIKE ILIKE BETWEEN EXISTS CASE WHEN THEN ELSE END DISTINCT ASC DESC OVER PARTITION ROWS RANGE UNBOUNDED PRECEDING
  FOLLOWING CURRENT ROW USING TRUE FALSE FILTER INTERVAL CAST NULLS FIRST LAST WINDOW QUALIFY RECURSIVE LATERAL ANY SOME`.split(/\s+/),
);

/** Words that start a new top-level line. Multi-word clauses are matched by lookahead. */
const CLAUSE_STARTS = new Set(["SELECT", "FROM", "WHERE", "HAVING", "LIMIT", "OFFSET", "WINDOW", "QUALIFY"]);
const JOIN_MODIFIERS = new Set(["INNER", "LEFT", "RIGHT", "FULL", "CROSS", "OUTER", "NATURAL"]);
const SET_OPS = new Set(["UNION", "INTERSECT", "EXCEPT"]);
/** After these, "(" is a grouping paren, not a function call. */
const PAREN_AFTER_KEYWORD = new Set([
  "IN", "AS", "ON", "AND", "OR", "NOT", "FROM", "JOIN", "WHERE", "THEN", "WHEN", "ELSE", "BY", "HAVING",
  "OVER", "EXISTS", "ANY", "SOME", "SELECT", "WITH", "USING", "UNION", "ALL", "BETWEEN", "LIKE", "IS",
]);

const TOKEN_RE = new RegExp(
  [
    String.raw`(--[^\n]*|\/\*[\s\S]*?\*\/)`, // 1 comment
    String.raw`([EeXxBb]?'(?:[^']|'')*')`, // 2 string (with E/X/B prefix)
    String.raw`("(?:[^"]|"")*")`, // 3 quoted identifier
    String.raw`(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)`, // 4 number
    String.raw`([\p{L}_$][\p{L}\p{N}_$]*(?:\.[\p{L}_*][\p{L}\p{N}_$]*)*)`, // 5 word (unicode, $param)
    String.raw`(::|[<>=!~^&|@#?:+\-*\/%]+)`, // 6 operator run, kept whole (->>, !~, <<, ...)
    String.raw`([(),;.])`, // 7 structural punctuation
    String.raw`(\S)`, // 8 anything else is kept, never dropped
  ].join("|"),
  "gu",
);

function tokenize(sql: string): SqlToken[] {
  const out: SqlToken[] = [];
  TOKEN_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = TOKEN_RE.exec(sql)) !== null) {
    if (m[1]) out.push({ text: m[1], type: "comment" });
    else if (m[2]) out.push({ text: m[2], type: "string" });
    else if (m[3]) out.push({ text: m[3], type: "ident" });
    else if (m[4]) out.push({ text: m[4], type: "number" });
    else if (m[5]) {
      const up = m[5].toUpperCase();
      out.push(
        !m[5].includes(".") && SQL_KEYWORDS.has(up)
          ? { text: up, type: "keyword" }
          : { text: m[5], type: "ident" },
      );
    } else if (m[6] || m[7]) out.push({ text: (m[6] ?? m[7])!, type: "punct" });
    else if (m[8]) out.push({ text: m[8], type: "other" });
  }
  return out;
}

interface Frame {
  /** Indent of the clause keywords inside this paren group. */
  base: number;
  subquery: boolean;
}

/** Re-flows SQL onto clause lines with indented lists and conditions. Never changes meaning. */
export function formatSql(sql: string): SqlLine[] {
  const tokens = tokenize(sql);
  const lines: SqlLine[] = [];
  let cur: SqlLine = { indent: 0, tokens: [] };
  const stack: Frame[] = [];
  let base = 0;
  let clause = "";
  let caseDepth = 0;
  const caseIndents: number[] = [];
  let inBetween = false;

  const flush = () => {
    if (cur.tokens.length) lines.push(cur);
    cur = { indent: 0, tokens: [] };
  };
  const newline = (indent: number) => {
    flush();
    cur.indent = indent;
  };
  const push = (t: SqlToken, space: boolean) => {
    if (cur.tokens.length && space) cur.tokens.push({ text: " ", type: "punct" });
    cur.tokens.push(t);
  };
  const upper = (i: number) => (tokens[i]?.type === "keyword" ? tokens[i]!.text : "");

  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i]!;
    const prev = cur.tokens.filter((x) => x.text !== " ").at(-1);
    const kw = t.type === "keyword" ? t.text : "";

    if (t.type === "comment") {
      newline(stack.length ? base + 1 : base);
      push(t, false);
      newline(base);
      continue;
    }

    if (t.text === ";") {
      push(t, false);
      flush();
      lines.push({ indent: 0, tokens: [] });
      base = 0;
      clause = "";
      stack.length = 0;
      caseDepth = 0;
      caseIndents.length = 0;
      continue;
    }

    if (t.text === "(") {
      const next = upper(i + 1);
      const isSub = next === "SELECT" || next === "WITH";
      const callLike = prev && (prev.type === "ident" || prev.type === "function") ? true : prev?.type === "keyword" && !PAREN_AFTER_KEYWORD.has(prev.text);
      push({ text: "(", type: "punct" }, !callLike && !!prev && prev.text !== "(");
      stack.push({ base, subquery: isSub });
      if (isSub) {
        base += 1;
        newline(base);
        clause = "";
      }
      continue;
    }

    if (t.text === ")") {
      const frame = stack.pop();
      if (frame?.subquery) {
        base = frame.base;
        newline(base);
      }
      push({ text: ")", type: "punct" }, false);
      continue;
    }

    if (t.text === ",") {
      push(t, false);
      const topLevelList = clause === "SELECT" && caseDepth === 0 && stack.every((f) => f.subquery);
      if (topLevelList) newline(base + 1);
      continue;
    }

    if (kw === "WITH" && cur.tokens.length === 0 && tokens[i - 1] === undefined) {
      push(t, false);
      continue;
    }

    if (kw === "SELECT") {
      newline(base);
      push(t, false);
      clause = "SELECT";
      newline(base + 1);
      if (upper(i + 1) === "DISTINCT") {
        push(tokens[++i]!, false);
      }
      continue;
    }
    if (CLAUSE_STARTS.has(kw)) {
      newline(base);
      push(t, false);
      clause = kw;
      continue;
    }
    if ((kw === "GROUP" || kw === "ORDER" || kw === "PARTITION") && upper(i + 1) === "BY") {
      const inWindow = stack.length > 0 && !stack[stack.length - 1]!.subquery;
      if (kw !== "PARTITION" && !inWindow) newline(base);
      if (kw !== "PARTITION" && !inWindow) clause = kw;
      push(t, inWindow && prev?.text !== "(");
      push(tokens[++i]!, true);
      continue;
    }
    if (SET_OPS.has(kw)) {
      newline(base);
      push(t, false);
      if (upper(i + 1) === "ALL" || upper(i + 1) === "DISTINCT") push(tokens[++i]!, true);
      newline(base);
      clause = "";
      continue;
    }
    if (kw === "JOIN" || JOIN_MODIFIERS.has(kw)) {
      // Start a line only at the first word of a join phrase.
      const prevIsModifier = prev?.type === "keyword" && JOIN_MODIFIERS.has(prev.text);
      if (!prevIsModifier) newline(base);
      push(t, prevIsModifier);
      clause = "JOIN";
      continue;
    }
    if (kw === "ON" && clause === "JOIN") {
      push(t, true);
      continue;
    }

    if (kw === "BETWEEN") inBetween = true;
    if ((kw === "AND" || kw === "OR") && !caseDepth) {
      if (kw === "AND" && inBetween) {
        inBetween = false;
        push(t, true);
      } else if (clause === "WHERE" || clause === "HAVING" || clause === "JOIN") {
        newline(base + 1);
        push(t, false);
      } else {
        push(t, true);
      }
      continue;
    }

    if (kw === "CASE") {
      caseDepth++;
      caseIndents.push(cur.indent);
      push(t, !!prev && prev.text !== "(");
      continue;
    }
    if (kw === "WHEN" || kw === "ELSE") {
      newline((caseIndents.at(-1) ?? cur.indent) + 1);
      push(t, false);
      continue;
    }
    if (kw === "END") {
      caseDepth = Math.max(0, caseDepth - 1);
      newline(caseIndents.pop() ?? cur.indent);
      push(t, false);
      continue;
    }

    // Plain token: choose spacing from its neighbours.
    const indexing = t.text === "[" && !!prev && (prev.type === "ident" || prev.text === "]" || prev.text === ")");
    const noSpaceBefore = t.text === "." || t.text === "::" || t.text === "]" || t.text === "}" || indexing;
    const afterNoSpace =
      prev?.text === "::" || prev?.text === "(" || prev?.text === "." || prev?.text === "[" || prev?.text === "{" || cur.tokens.length === 0;
    const isFn = t.type === "ident" && tokens[i + 1]?.text === "(";
    push(isFn ? { ...t, type: "function" } : t, !noSpaceBefore && !afterNoSpace);
  }
  flush();
  while (lines.length && lines[lines.length - 1]!.tokens.length === 0) lines.pop();
  return lines;
}

export function sqlLinesToText(lines: SqlLine[]): string {
  return lines.map((l) => (l.tokens.length ? "  ".repeat(l.indent) + l.tokens.map((t) => t.text).join("") : "")).join("\n");
}

export function formatSqlText(sql: string): string {
  return sqlLinesToText(formatSql(sql));
}

/** Non-whitespace characters, with keyword case folded: what formatting must never change. */
const skeleton = (sql: string) => sql.replace(/\s+/g, "").toLowerCase();

/**
 * Format user-written SQL for the editor. Returns null when the result would not
 * contain exactly the same non-whitespace characters, so a formatter bug can
 * never delete or alter what the user typed.
 */
export function safeFormatSql(sql: string): string | null {
  const formatted = formatSqlText(sql);
  return skeleton(formatted) === skeleton(sql) ? formatted : null;
}
