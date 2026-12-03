"""Tests run with the app's defaults, whatever is in the developer's local .env.

The backend loads the repository-root `.env` when it is imported, so a local setting such as
SECUREQUERY_CHECKER=llm would otherwise change which code path every test exercises. Tests that need a
setting set it themselves with monkeypatch.
"""
import pytest

LOCAL_SETTINGS = (
    "SECUREQUERY_CHECKER",
    "SECUREQUERY_CHECKER_ATTEMPTS",
    "SECUREQUERY_CROSS_CHECK",
    "SECUREQUERY_DEBUG",
    "SECUREQUERY_VIZ_MODEL",
    "SECUREQUERY_ENGINE",
    "SECUREQUERY_PYTHON_SANDBOX",
    "FORGE_FAKE_AI",
    "CHECKER_PROVIDER",
)


@pytest.fixture(autouse=True)
def _default_settings(monkeypatch):
    for name in LOCAL_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    # Most tests look at the details of a disagreement, so debug output is on here. The app's own default is off;
    # the tests for that set SECUREQUERY_DEBUG=off themselves.
    monkeypatch.setenv("SECUREQUERY_DEBUG", "on")
    # Tests that fake the chart-picking model expect it to be asked; the app skips it for simple results.
    monkeypatch.setenv("SECUREQUERY_VIZ_MODEL", "always")
    # Many repair tests select an identifier on purpose; the identifier rule has its own tests, which switch it on.
    monkeypatch.setenv("SECUREQUERY_BLOCK_IDENTIFIERS", "off")
