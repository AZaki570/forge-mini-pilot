"""Checks generated code, then runs it in a separate Python process with a time limit.

This is a guard, not a hardened jail. Real isolation is the Azure container (PLAN.md task D2).
"""
import ast
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterable

import pandas as pd

from forge.contracts import RunResult

BANNED_NAMES = {
    "open", "exec", "eval", "compile", "__import__", "getattr", "setattr", "delattr",
    "globals", "locals", "vars", "input", "breakpoint",
}
# The frame is already loaded, so code never needs read_*. Only these to_* methods are allowed,
# because the rest (to_csv, to_html, to_string, ...) can write files.
SAFE_CONVERSIONS = {
    "to_numpy", "to_list", "to_dict", "to_frame", "to_datetime", "to_numeric",
    "to_timedelta", "to_period", "to_timestamp", "to_pydatetime",
}
FILE_ATTRS = {"load", "save", "savez", "savez_compressed", "savetxt", "loadtxt", "genfromtxt",
              "fromfile", "tofile", "memmap", "fromregex", "dump", "savefig", "plot", "style", "open",
              "get_handle", "HDFStore", "ExcelWriter", "DataSource", "io", "lib"}
# `pd.` and `np.` may only reach these names. Everything else in those modules (pd.io, np.lib, ...)
# is off limits, which closes the paths to file and system access inside the libraries.
PD_ALLOWED = {
    "DataFrame", "Series", "Index", "Categorical", "Interval", "IntervalIndex", "Timestamp", "Timedelta",
    "DateOffset", "NA", "NaT", "concat", "merge", "crosstab", "pivot_table", "melt", "cut", "qcut",
    "factorize", "unique", "get_dummies", "date_range", "isna", "isnull", "notna", "notnull",
    "to_datetime", "to_numeric", "to_timedelta",
}
NP_ALLOWED = {
    "abs", "absolute", "all", "any", "arange", "argmax", "argmin", "argsort", "around", "array", "ceil",
    "clip", "corrcoef", "count_nonzero", "cumprod", "cumsum", "diff", "digitize", "divide", "e", "exp",
    "float64", "floor", "histogram", "inf", "int64", "isfinite", "isin", "isinf", "isnan", "log", "log10",
    "log2", "logical_and", "logical_not", "logical_or", "max", "maximum", "mean", "median", "min",
    "minimum", "nan", "nan_to_num", "nanmax", "nanmean", "nanmedian", "nanmin", "nanpercentile",
    "nanprod", "nanstd", "nansum", "nanvar", "percentile", "pi", "prod", "quantile", "round", "select",
    "sign", "sort", "sqrt", "std", "sum", "unique", "var", "where",
}
MODULE_ALLOWED = {"pd": PD_ALLOWED, "np": NP_ALLOWED}
MAX_TEXT_ANSWER = 200
MAX_TABLE_ROWS = 100  # same as the SQL agent's DEFAULT_MAX_ROWS

# Runs inside the child process. Reads the frame and code from its working directory,
# writes the outcome to result.json.
RUNNER = r'''
import builtins, json, math, resource, signal, sys
import numpy as np
import pandas as pd

df = pd.read_pickle("frame.pkl")
code = open("code.py").read()
# From here on the process may not write file contents, and memory is capped where the OS allows.
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
try:
    resource.setrlimit(resource.RLIMIT_AS, (4 * 1024**3, 4 * 1024**3))
except (ValueError, OSError):
    pass
out = sys.stdout

SAFE = ("abs all any bool dict enumerate float int isinstance len list max min print range "
        "round set sorted str sum tuple zip True False None ValueError KeyError").split()
safe_builtins = {name: getattr(builtins, name) for name in SAFE}
safe_builtins["print"] = lambda *args, **kwargs: None  # stdout carries the result


def cell(value):
    if value is None:
        return None
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (bool, int, float, str)):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def table(value):
    if isinstance(value, pd.Series):
        value = value.to_frame()
    if any(name is not None for name in value.index.names):
        value = value.reset_index()  # group keys live in a named index after groupby
    if len(value) == 0:
        return None, "answer table has no rows"
    if len(value) > MAX_TABLE_ROWS:
        return None, f"answer table has more than {MAX_TABLE_ROWS} rows, too large to check"
    columns = [str(name) for name in value.columns]
    rows = [dict(zip(columns, map(cell, record))) for record in value.itertuples(index=False, name=None)]
    return {"columns": columns, "rows": rows}, None


def convert(value):
    if isinstance(value, (pd.DataFrame, pd.Series)):
        return table(value)
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bool):
        return value, None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None, "answer is NaN"
        return value, None
    if isinstance(value, str) and value.strip().lower() in {"", "nan", "none", "nat", "inf", "-inf", "<na>"}:
        return None, "answer is NaN or missing"
    if isinstance(value, str) and len(value) <= MAX_TEXT_ANSWER:
        return value, None
    hint = (" For a result with one row per group, set answer to a DataFrame, for example "
            "df.groupby('col')['x'].mean().reset_index(), not a dict or list." if isinstance(value, (dict, list, tuple)) else "")
    return None, f"answer must be a number or short string, or a small table, got {type(value).__name__}.{hint}"


try:
    scope = {"__builtins__": safe_builtins, "df": df, "pd": pd, "np": np}
    exec(code, scope)
    if "answer" not in scope:
        result = {"ok": False, "error": "code did not set answer"}
    else:
        answer, error = convert(scope["answer"])
        result = {"ok": error is None, "answer": answer, "error": error}
except Exception as exc:
    result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
out.write("\n" + json.dumps(result) + "\n")
out.flush()
'''.replace("MAX_TEXT_ANSWER", str(MAX_TEXT_ANSWER)).replace("MAX_TABLE_ROWS", str(MAX_TABLE_ROWS))


class UnsafeCode(ValueError):
    pass


def _blocked_attr(attr: str) -> bool:
    return (attr.startswith(("__", "read_")) or attr in FILE_ATTRS or attr in {"eval", "system"}
            or (attr.startswith("to_") and attr not in SAFE_CONVERSIONS))


def validate_code(code: str) -> None:
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, MemoryError, RecursionError) as exc:
        raise UnsafeCode(f"code does not parse ({type(exc).__name__})") from exc
    module_roots = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise UnsafeCode("imports are not allowed")
        if isinstance(node, ast.Attribute):
            attr = node.attr
            if isinstance(node.value, ast.Name) and node.value.id in MODULE_ALLOWED:
                module_roots.add(id(node.value))
                if attr not in MODULE_ALLOWED[node.value.id]:
                    raise UnsafeCode(f"'{node.value.id}.{attr}' is not allowed")
            if _blocked_attr(attr):
                raise UnsafeCode(f"'.{attr}' is not allowed")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _blocked_attr(node.value):
            raise UnsafeCode(f"the string '{node.value}' names a blocked method")
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id in BANNED_NAMES or node.id.startswith("__"):
                raise UnsafeCode(f"'{node.id}' is not allowed")
            if node.id in MODULE_ALLOWED and id(node) not in module_roots:
                raise UnsafeCode(f"'{node.id}' may only be used as {node.id}.<function>")


def columns_in_code(code: str, columns: Iterable[str]) -> set[str]:
    known = set(columns)
    found = set()
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in known:
            found.add(node.value)
        elif isinstance(node, ast.Attribute) and node.attr in known:
            found.add(node.attr)
    return found


class Sandbox:
    def __init__(self, df: pd.DataFrame):
        self.df = df

    def run(self, code: str, timeout: float = 20.0) -> RunResult:
        try:
            validate_code(code)
        except UnsafeCode as exc:
            return RunResult(ok=False, error=f"Unsafe code: {exc}")
        result = self._execute(code, timeout)
        if result.ok:
            result.column_summary = self._column_summary(code)
        return result

    def _execute(self, code: str, timeout: float) -> RunResult:
        """Runs code in the child process without the static check. Use run()."""
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            self.df.to_pickle(workdir / "frame.pkl")
            (workdir / "code.py").write_text(code)
            try:
                child = subprocess.run(
                    [sys.executable, "-I", "-c", RUNNER],
                    cwd=workdir, env={}, timeout=timeout, capture_output=True, text=True,
                )
            except subprocess.TimeoutExpired:
                return RunResult(ok=False, error=f"code timed out after {timeout:g} seconds")
        lines = child.stdout.strip().splitlines()
        try:
            return RunResult(**json.loads(lines[-1]))
        except (IndexError, ValueError, TypeError):
            return RunResult(ok=False, error="code crashed without a result")

    def _column_summary(self, code: str) -> dict[str, list[float]]:
        summary = {}
        for name in sorted(columns_in_code(code, self.df.columns)):
            values = self.df[name]
            if pd.api.types.is_numeric_dtype(values) and values.notna().any():
                summary[name] = [float(values.min()), float(values.max())]
        return summary
