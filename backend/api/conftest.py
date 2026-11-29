"""Test setup shared by the API tests (chart-script mechanics run on tiny data)."""
import pytest


@pytest.fixture(autouse=True)
def _chart_mechanics_tests_use_tiny_data(monkeypatch):
    """The sandbox and wiring tests check chart scripts on tiny data; the usefulness filter has its own tests."""
    monkeypatch.setenv("SECUREQUERY_VIZ_FILTER", "off")


@pytest.fixture(autouse=True)
def _every_round_runs_unless_a_test_asks_for_the_stop(monkeypatch):
    """These tests count rounds; stopping after the same failure twice has its own tests (backend/tests/test_call_budget.py)."""
    monkeypatch.setenv("SECUREQUERY_CROSS_CHECK_STOP_REPEATS", "off")
