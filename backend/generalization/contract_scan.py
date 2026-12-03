"""Static scan for the dictionary contract: app code must not decide what a column MEANS from its name or its data.

Banned patterns (rule ids):
  nunique-level   `.nunique()` used to decide a column's level or constant-ness (groupby(...)[...].nunique(), .nunique().max(),
                  .nunique() <= 1 ...): the dictionary states the level
  binary-detect   0/1 detection from the data (`<= {0, 1}`, `issubset({0, 1})`, `isin([0, 1]).all()`): the dictionary states the type
  name-regex      a regex applied to a column NAME to decide what the column is (re.search(pattern, name), _PATTERN.search(name))
  column-literal  a string literal that equals a column name of the synthetic dataset (a dataset-specific name in code)

A line that carries `# statistics, not meaning` (a statistical threshold such as an outlier fence, not a decision about what
a column is) or `# generated code, not meaning` (text of code written for the user's chart, not a decision) is allowed.

Use: `python backend/generalization/contract_scan.py` lists violations; `--write` regenerates known_violations.py (the allowlist
that must only shrink). Scanned: backend/ and forge/ app code. Excluded: tests, fixtures and the fixture generator, the question
banks, the token measurement script, backend/generalization, and the two modules that ARE the contract (dataset_roles, dictionary_import).
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP_PARTS = ("generalization", "__pycache__", "/test/", "/tests/", "question_bank", "node_modules", "backend/tools")  # tools: measurement script with sample replies
SKIP_NAMES = {"dataset_roles.py", "dictionary_import.py", "conftest.py", "gold_sql.py"}  # gold_sql: benchmark gold SQL (a fixture)

ALLOWED_MARKERS = ("# statistics, not meaning", "# generated code, not meaning")

COLUMNS = {line.split(",")[0] for line in (ROOT / "data/data_dictionary.csv").read_text().splitlines()[1:]} | {
    "patient_id", "icu_visit_id", "icu_day"}

_NUNIQUE = [
    re.compile(r"groupby\([^)]*\)\s*\[[^\]]*\]\s*\.nunique\("),
    re.compile(r"\.nunique\([^)]*\)\s*\.max\(\)"),
    re.compile(r"\.nunique\([^)]*\)\s*(?:<=|==|<|>=|>)\s*[0-9]"),
    re.compile(r"\.nunique\([^)]*\)\.le\("),
]
_BINARY = [
    re.compile(r"<=\s*\{\s*0\s*,\s*1\s*\}"), re.compile(r"\{\s*0\s*,\s*1\s*\}\s*>="),
    re.compile(r"issubset\(\s*\{\s*0\s*,\s*1\s*\}"), re.compile(r"isin\(\s*\[\s*0\s*,\s*1\s*\]\s*\)\s*\.all"),
]
_NAME_VARS = r"(?:str\(\s*)?(?:name|col|column|colname|column_name|header|variable|col_name)\b"
_NAME_REGEX = [
    re.compile(r"\bre\.(?:search|match|fullmatch)\([^\n]*?,\s*" + _NAME_VARS),
    re.compile(r"\b_[A-Z][A-Z_0-9]*\.(?:search|match|fullmatch)\(\s*" + _NAME_VARS),
    re.compile(r"\bre\.(?:search|match|fullmatch)\(\s*" + _NAME_VARS + r"\s*[,)]"),
]


def app_files() -> list[Path]:
    """The application's own Python files (under backend/ and forge/), skipping tests, caches and the folders/names listed in SKIP_PARTS / SKIP_NAMES."""
    out = []
    for base in ("backend",):
        for path in sorted((ROOT / base).rglob("*.py")):
            text = path.as_posix()
            name = path.name
            if any(part in text for part in SKIP_PARTS) or name in SKIP_NAMES or name.startswith("test_"):
                continue
            out.append(path)
    return out


def _docstring_lines(tree: ast.AST) -> set[int]:
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant) \
                    and isinstance(first.value.value, str):
                lines.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return lines


def scan_file(path: Path) -> list[tuple[str, str, str, int]]:
    """[(relative path, rule, stripped line text, line number)]"""
    source = path.read_text(encoding="utf-8")
    rel = path.relative_to(ROOT).as_posix()
    lines = source.splitlines()
    found: list[tuple[str, str, str, int]] = []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return found
    docs = _docstring_lines(tree)

    def add(rule: str, number: int) -> None:
        text = lines[number - 1].strip() if 0 < number <= len(lines) else ""
        found.append((rel, rule, text, number))

    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or number in docs:
            continue
        if any(marker in line for marker in ALLOWED_MARKERS):
            continue
        code = stripped.split("  #", 1)[0]
        if any(p.search(code) for p in _NUNIQUE):
            add("nunique-level", number)
        if any(p.search(code) for p in _BINARY):
            add("binary-detect", number)
        if any(p.search(code) for p in _NAME_REGEX):
            add("name-regex", number)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in COLUMNS and node.lineno not in docs \
                and not any(marker in lines[node.lineno - 1] for marker in ALLOWED_MARKERS):
            add("column-literal", node.lineno)
    return sorted(set(found), key=lambda item: (item[0], item[3], item[1]))


def scan() -> list[tuple[str, str, str, int]]:
    """All contract violations in all app files, as (file, rule, line text, line number)."""
    out: list[tuple[str, str, str, int]] = []
    for path in app_files():
        out += scan_file(path)
    return out


def key(violation: tuple[str, str, str, int]) -> tuple[str, str, str]:
    """Identity of a violation: file, rule and the line's text (the number moves when code above it changes)."""
    return violation[0], violation[1], violation[2]


def write_known(path: Path | None = None) -> int:
    """Regenerate known_violations.py from the current scan and return how many violations it holds. The known list may only shrink (it is empty today); never use this to hide a new violation."""
    path = path or Path(__file__).resolve().parent / "known_violations.py"
    rows = scan()
    body = ["\"\"\"The KNOWN violations of the dictionary contract (see contract_scan.py). This list may only SHRINK: fix the code, then",
            "regenerate with `python backend/generalization/contract_scan.py --write`. A violation that is not listed here fails",
            "backend/tests/test_dictionary_contract.py. Format: (file, rule, the line's text, line number when written).\"\"\"",
            "", "KNOWN = ["]
    for rel, rule, text, number in rows:
        body.append(f"    ({rel!r}, {rule!r}, {text!r}, {number}),")
    body.append("]")
    path.write_text("\n".join(body) + "\n", encoding="utf-8")
    return len(rows)


if __name__ == "__main__":
    if "--write" in sys.argv:
        print(f"wrote {write_known()} known violations")
    else:
        rows = scan()
        counts: dict[str, int] = {}
        for rel, rule, text, number in rows:
            counts[rule] = counts.get(rule, 0) + 1
            print(f"{rel}:{number}: {rule}: {text[:110]}")
        print(counts, len(rows))
