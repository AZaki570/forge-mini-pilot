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
              "fromfile", "tofile", "memmap"}
MAX_TEXT_ANSWER = 200

# Runs inside the child process. Reads the frame and code from its working directory,
# writes the outcome to result.json.
RUNNER = r'''
import builtins, json, math
import numpy as np
import pandas as pd

SAFE = ("abs all any bool dict enumerate float int isinstance len list max min print range "
        "round set sorted str sum tuple zip True False None ValueError KeyError").split()
safe_builtins = {name: getattr(builtins, name) for name in SAFE}


def convert(value):
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bool):
        return value, None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None, "answer is NaN"
        return value, None
    if isinstance(value, str) and len(value) <= MAX_TEXT_ANSWER:
        return value, None
    return None, f"answer must be a number or short string, got {type(value).__name__}"


try:
    scope = {"__builtins__": safe_builtins, "df": pd.read_pickle("frame.pkl").copy(), "pd": pd, "np": np}
    exec(open("code.py").read(), scope)
    if "answer" not in scope:
        result = {"ok": False, "error": "code did not set answer"}
    else:
        answer, error = convert(scope["answer"])
        result = {"ok": error is None, "answer": answer, "error": error}
except Exception as exc:
    result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
with open("result.json", "w") as f:
    json.dump(result, f)
'''.replace("MAX_TEXT_ANSWER", str(MAX_TEXT_ANSWER))


class UnsafeCode(ValueError):
    pass


def validate_code(code: str) -> None:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise UnsafeCode(f"code does not parse: {exc.msg}") from exc
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise UnsafeCode("imports are not allowed")
        if isinstance(node, ast.Name) and (node.id in BANNED_NAMES or node.id.startswith("__")):
            raise UnsafeCode(f"'{node.id}' is not allowed")
        if isinstance(node, ast.Attribute):
            attr = node.attr
            if attr.startswith("__") or attr in {"eval", "system"}:
                raise UnsafeCode(f"'.{attr}' is not allowed")
            if attr.startswith("read_") or attr in FILE_ATTRS or (
                attr.startswith("to_") and attr not in SAFE_CONVERSIONS
            ):
                raise UnsafeCode(f"'.{attr}' reads or writes files")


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
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            self.df.to_pickle(workdir / "frame.pkl")
            (workdir / "code.py").write_text(code)
            try:
                subprocess.run(
                    [sys.executable, "-I", "-c", RUNNER],
                    cwd=workdir, env={}, timeout=timeout, capture_output=True,
                )
            except subprocess.TimeoutExpired:
                return RunResult(ok=False, error=f"code timed out after {timeout:g} seconds")
            result_file = workdir / "result.json"
            if not result_file.exists():
                return RunResult(ok=False, error="code crashed without a result")
            result = RunResult(**json.loads(result_file.read_text()))
        if result.ok:
            result.column_summary = self._column_summary(code)
        return result

    def _column_summary(self, code: str) -> dict[str, list[float]]:
        summary = {}
        for name in sorted(columns_in_code(code, self.df.columns)):
            values = self.df[name]
            if pd.api.types.is_numeric_dtype(values) and values.notna().any():
                summary[name] = [float(values.min()), float(values.max())]
        return summary
