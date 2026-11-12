import { describe, expect, it } from "vitest";
import { formatSql, formatSqlText, safeFormatSql } from "./sqlFormat";

const squash = (s: string) => s.replace(/\s+/g, "").toUpperCase();

describe("formatSqlText", () => {
  it("puts clauses on their own lines and indents lists and conditions", () => {
    const out = formatSqlText(
      "SELECT sex, COUNT(*) AS n FROM t WHERE a = 1 AND b = 2 GROUP BY sex ORDER BY n DESC LIMIT 5",
    );
    expect(out).toBe(
      [
        "SELECT",
        "  sex,",
        "  COUNT(*) AS n",
        "FROM t",
        "WHERE a = 1",
        "  AND b = 2",
        "GROUP BY sex",
        "ORDER BY n DESC",
        "LIMIT 5",
      ].join("\n"),
    );
  });

  it("keeps BETWEEN ... AND on one line and lays out CASE", () => {
    const out = formatSqlText(
      "SELECT CASE WHEN x > 1 THEN 'a' ELSE 'b' END AS g FROM t WHERE y BETWEEN 1 AND 5 AND z = 2",
    );
    expect(out).toContain("WHERE y BETWEEN 1 AND 5\n  AND z = 2");
    expect(out).toContain("  CASE\n    WHEN x > 1 THEN 'a'\n    ELSE 'b'\n  END AS g");
  });

  it("indents subqueries, keeps comments and string contents intact", () => {
    const sql = "-- note\nSELECT a FROM t WHERE b IN (SELECT b FROM u WHERE c = 'x  and  y')";
    const out = formatSqlText(sql);
    expect(out.startsWith("-- note\nSELECT")).toBe(true);
    expect(out).toContain("'x  and  y'");
    expect(out).toContain("IN (\n  SELECT");
  });

  it("never changes the statement apart from whitespace and keyword case", () => {
    const sql =
      "select a,b from t left join u on t.id=u.id where a>1 and b<>2 group by a having count(*)>3 order by a limit 2;";
    expect(squash(formatSqlText(sql))).toBe(squash(sql));
  });

  it("tags functions, keywords, strings and numbers for highlighting", () => {
    const tokens = formatSql("SELECT COUNT(*) FROM t WHERE n > 3 AND s = 'x'").flatMap((l) => l.tokens);
    const type = (text: string) => tokens.find((t) => t.text === text)?.type;
    expect(type("COUNT")).toBe("function");
    expect(type("FROM")).toBe("keyword");
    expect(type("3")).toBe("number");
    expect(type("'x'")).toBe("string");
  });
});

describe("safeFormatSql", () => {
  const cases = [
    "SELECT list[1], arr[2:3] FROM patients",
    "SELECT j->>'k' AS v, j->'a' FROM patients",
    "SELECT * FROM patients WHERE name ~ 'a.*' AND x !~ 'b'",
    "SELECT größe, \"Age Group\" FROM patients",
    "SELECT 1 << 2, 4 >> 1, a ** 2, a // 2 FROM patients",
    "SELECT {'a': 1, 'b': 2} AS s, [1, 2, 3] AS l",
    "SELECT E'a\\nb', x'ff' FROM patients",
    "SELECT $1, a || b FROM patients WHERE x <@ y",
  ];
  for (const sql of cases) {
    it(`keeps every character: ${sql}`, () => {
      const out = safeFormatSql(sql);
      expect(out).not.toBeNull();
      expect(out!.replace(/\s+/g, "").toLowerCase()).toBe(sql.replace(/\s+/g, "").toLowerCase());
    });
  }

  it("does not split multi-character operators", () => {
    const out = safeFormatSql("SELECT j->>'k' FROM patients")!;
    expect(out).toContain("->>");
    expect(safeFormatSql("SELECT a!~'x' FROM t")!).toContain("!~");
  });

  it("keeps indexing tight", () => {
    expect(safeFormatSql("SELECT list[1] FROM t")!).toContain("list[1]");
  });
});
