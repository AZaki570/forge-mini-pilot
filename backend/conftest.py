"""Expose backend modules and shared test helpers to the backend test tree."""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
REPO_ROOT = BACKEND_DIR.parent
TESTS_DIR = BACKEND_DIR / "tests"

for directory in (TESTS_DIR, BACKEND_DIR, REPO_ROOT):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
