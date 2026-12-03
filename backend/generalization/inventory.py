"""Inventory of dataset-specific literals in the app code (column names, table name, level words, units).

Run: python backend/generalization/inventory.py [--json out.json]
Each hit is classified by where it sits in the source:
  doc      docstring or comment (harmless)
  prompt   a long string that is sent to a model (a documentation example: the model sees the dataset's own names anyway)
  regex    a pattern passed to re.* (vocabulary or a name pattern: check by hand)
  code     a short literal that drives logic: a set/dict/compare/call argument (possible dataset coupling)
"""
from __future__ import annotations

import ast
import collections
import io
import json
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP = ("generalization", "__pycache__", "/test", "test_", "conftest", "question_bank", "node_modules")

COLUMNS = [line.split(",")[0] for line in (ROOT / "data/data_dictionary.csv").read_text().splitlines()[1:]]
# names the code uses as stand-ins for the dataset's keys
EXTRA_NAMES = ["patient_id", "icu_visit_id", "icu_day"]
LEVEL_WORDS = ['"Patient"', '"Visit"', '"Day"', "'Patient'", "'Visit'", "'Day'"]
TABLE = [r"\bpatients\b", r"\bpatient_summary\b"]
UNITS = [r"\bmmhg\b", r"\bmmol\b", r"mg/dl", r"\bbpm\b", r"k_per_ul", r"\bmg_dl\b", r"\bcelsius\b"]

NAME_RE = re.compile(r"\b(" + "|".join(map(re.escape, sorted(set(COLUMNS + EXTRA_NAMES), key=len, reverse=True))) + r")\b")
LEVEL_RE = re.compile("|".join(map(re.escape, LEVEL_WORDS)))
TABLE_RE = re.compile("|".join(TABLE))
UNIT_RE = re.compile("|".join(UNITS), re.IGNORECASE)


def app_files() -> list[Path]:
    """App Python files (backend/, forge/) plus backend markdown prompts, skipping the folders in SKIP and this package."""
    out = []
    for base in ("backend",):
        for path in (ROOT / base).rglob("*.py"):
            text = str(path)
            if any(skip in text for skip in SKIP):
                continue
            out.append(path)
    out += [p for p in (ROOT / "backend").rglob("*.md") if "generalization" not in str(p)]
    return sorted(out)


def _string_regions(source: str) -> dict[int, str]:
    """line -> region kind for lines inside string constants."""
    regions: dict[int, str] = {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return regions
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant) and isinstance(first.value.value, str):
                docstrings.add(id(first.value))
    re_args = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == "re":
            for arg in node.args[:1]:
                re_args.add(id(arg))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            kind = "doc" if id(node) in docstrings else "regex" if id(node) in re_args else None
            if kind is None:
                kind = "prompt" if len(node.value) > 60 or "\n" in node.value else "code"
            for line in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                regions.setdefault(line, kind)
    return regions


def _comment_lines(source: str) -> set[int]:
    lines = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.COMMENT:
                lines.add(tok.start[0])
    except (tokenize.TokenError, IndentationError):
        pass
    return lines


def scan() -> list[dict]:
    """Every hit of a dataset-specific literal (column name, table name, unit, level word) as a dict with file, line, what, token, region (doc, prompt, regex, code ...) and the line text."""
    hits: list[dict] = []
    for path in app_files():
        source = path.read_text(errors="ignore")
        rel = str(path.relative_to(ROOT))
        if path.suffix == ".md":
            for number, line in enumerate(source.splitlines(), 1):
                for pattern, what in ((NAME_RE, "column"), (TABLE_RE, "table"), (UNIT_RE, "unit")):
                    for match in pattern.finditer(line):
                        hits.append({"file": rel, "line": number, "what": what, "token": match.group(0), "region": "prompt", "text": line.strip()[:160]})
            continue
        regions = _string_regions(source)
        comments = _comment_lines(source)
        for number, line in enumerate(source.splitlines(), 1):
            region = regions.get(number)
            if region is None:
                region = "doc" if number in comments and "#" in line and not line.strip().split("#")[0].strip() else "code"
            for pattern, what in ((NAME_RE, "column"), (TABLE_RE, "table"), (UNIT_RE, "unit"), (LEVEL_RE, "level")):
                for match in pattern.finditer(line):
                    hits.append({"file": rel, "line": number, "what": what, "token": match.group(0), "region": region, "text": line.strip()[:160]})
    return hits


def summary(hits: list[dict]) -> dict:
    """Hit counts per file and per region, for the printed report."""
    by_file = collections.defaultdict(collections.Counter)
    for h in hits:
        by_file[h["file"]][(h["what"], h["region"])] += 1
    return {f: {f"{w}/{r}": n for (w, r), n in c.items()} for f, c in by_file.items()}


if __name__ == "__main__":
    hits = scan()
    counts = collections.Counter((h["what"], h["region"]) for h in hits)
    print(f"{len(hits)} hits")
    for key, n in sorted(counts.items()):
        print(f"  {key[0]:7} {key[1]:7} {n}")
    if "--json" in sys.argv:
        Path(sys.argv[sys.argv.index("--json") + 1]).write_text(json.dumps(hits, indent=1))
