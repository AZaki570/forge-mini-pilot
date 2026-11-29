"""Local switch for the independent cross-check.

Set SECUREQUERY_CROSS_CHECK=off (also 0, false or no) in the backend environment or `.env` to skip the second
check: the SQL agent's answer is returned directly, one model call per question, with a "Not cross-checked"
label. Unset or anything else means on. It is read on every question, so it takes effect after a restart (or
immediately if the process environment is changed).
"""
import os

CROSS_CHECK_ENV = "SECUREQUERY_CROSS_CHECK"
_OFF = {"0", "off", "false", "no"}


CHECKER_ENV = "SECUREQUERY_CHECKER"


def checker_kind() -> str:
    """Which second method checks the SQL agent: "pandas" (default) or "llm" (the separate SQL checker)."""
    return "llm" if os.getenv(CHECKER_ENV, "pandas").strip().lower() == "llm" else "pandas"


def cross_check_enabled() -> bool:
    """True unless SECUREQUERY_CROSS_CHECK is off, 0, false or no."""
    return os.getenv(CROSS_CHECK_ENV, "on").strip().lower() not in _OFF


def cross_check_rounds() -> int:
    """How many rounds of write, check and compare to try (1 to 4, default 3). After the last, the SQL agent's
    answer is shown marked as not verified instead of being withheld."""
    try:
        return min(4, max(1, int(os.getenv("SECUREQUERY_CROSS_CHECK_ROUNDS", "3"))))
    except ValueError:
        return 3


DEBUG_ENV = "SECUREQUERY_DEBUG"


def debug_output_enabled() -> bool:
    """SECUREQUERY_DEBUG=on (also 1, true or yes) shows the full explanation when the two methods disagree: what each
    did, the SQL and the suggestions. Off (the default) gives only a short "I can't answer this question" message."""
    return os.getenv(DEBUG_ENV, "off").strip().lower() in {"1", "on", "true", "yes"}
