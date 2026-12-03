"""Test setup for backend/verification: puts backend on sys.path and keeps the repeat-failure stop off by default."""

import pytest
import sys
from pathlib import Path

# backend/verification/test -> backend
BACKEND_ROOT = Path(__file__).resolve().parents[2]

backend_str = str(BACKEND_ROOT)
if backend_str not in sys.path:
    sys.path.insert(0, backend_str)


@pytest.fixture(autouse=True)
def _every_round_runs_unless_a_test_asks_for_the_stop(monkeypatch):
    """These tests count rounds; stopping after the same failure twice has its own tests (backend/tests/test_call_budget.py)."""
    monkeypatch.setenv("SECUREQUERY_CROSS_CHECK_STOP_REPEATS", "off")
