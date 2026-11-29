"""Shared helpers for the py_sandbox tests: a small synthetic DataFrame and thin wrappers around `run_python`. Synthetic data only."""

import os
import subprocess
import sys

import pandas as pd

from py_sandbox.runner import BACKEND_ROOT, run_python

FRAME = pd.DataFrame(
    {
        "patient_id": [f"P{i}" for i in range(8)],
        "age": [40, 55, 70, 82, 30, 61, 47, 90],
        "sex": ["F", "M", "F", "M", "F", "M", "F", "M"],
        "died": [0, 0, 1, 1, 0, 0, 1, 1],
    }
)
DICTIONARY = pd.DataFrame({"column": ["age", "sex", "died"], "description": ["Age", "Sex", "Died"]})
AGE_SUM = int(FRAME["age"].sum())

AUDIT_ONLY = frozenset({"rlimit", "audit"})
RUNTIME_LAYERS = frozenset({"builtins", "neutralize", "rlimit", "audit"})  # everything except static validation


def run(code, **kw):
    return run_python(FRAME, DICTIONARY, code, **kw)


def hooked(script: str, timeout: float = 30.0) -> subprocess.CompletedProcess:
    """Run ``script`` in a bare interpreter with only the audit hook (and optionally limits) installed."""
    boot = (
        "import sys; sys.path.insert(0, %r)\n"
        "from py_sandbox import child\n"
        "import socket, subprocess, ctypes, shutil, os\n"  # preloaded: the hook must still stop their actions
        "child.install_audit_hook(child.read_roots())\n" % BACKEND_ROOT
    )
    return subprocess.run(
        [sys.executable, "-I", "-c", boot + script],
        capture_output=True,
        text=True,
        timeout=timeout,
        env={"PATH": "/usr/bin:/bin"},
    )
