"""A short "understand the question" step that runs before SQL is written.

Long questions with several conditions and measures are where the small local model slips: it starts writing SQL
before it has settled what is being asked. This step asks for a plain-language reading first (who is counted,
which conditions, which measures, what shape the answer takes), with no SQL and no column names. That reading is
handed to the SQL step as a checklist.

It is skipped for short questions with no cohort, window or comparison wording, switched off with
SECUREQUERY_UNDERSTAND=off and forced for every question with SECUREQUERY_UNDERSTAND=always, and a failure just means the SQL
step runs as before. It never sees values from the data.
"""
from __future__ import annotations

import os
import re
import logging
import threading
from typing import Callable

from core import call_budget

try:  # the same logger the SQL agent writes to, so a failed reading shows up next to the question's other lines
    from sql_agent.config import logger
    from sql_agent.pydantic_warm import retry_after_build_race
except ImportError:  # pragma: no cover - used outside the backend path
    logger = logging.getLogger(__name__)

    def retry_after_build_race(call):
        return call()

UNDERSTAND_SYSTEM = """You read a question about an ICU dataset and restate it as a checklist. Do NOT write SQL and do
not guess numbers. Each row of the dataset is one ICU day of one patient, not one patient.
Reply with these lines only, each short, and copy every number and comparison word from the question exactly:
Population: who is counted (patients, or patient-days) and the unit of the answer.
Cohort conditions: every filter that decides who is in the group, one per line, as "<what> <comparison> <value>"
with the direction written as >=, >, <, <= or =. Say for each whether it is a patient attribute (fixed for the whole
stay) or a daily one, and give its day window ("first 3 ICU days", "any day of the stay", "day 1"). If two
conditions must hold "on the same day", write one line saying they hold together on the same day (AND), within that window.
Measures: every number asked for, one per line, as "<measure>: per patient or per day; scope = cohort window or whole
stay; cut-off = <comparison and value>, if any". Percentages are 0 to 100. Outcomes, stay length and admission
scores are per patient and cover the whole stay. A worst or peak daily value is taken per patient first.
Breakdown: the groups the user asked for, or "none". Do not add groups.
Answer shape: one value, one row per group, a ranking, or a trend, and how many columns (one per measure)."""

_MIN_WORDS = 20
_SIMPLE_WORDS = 18
# Wording that means a cohort, a window, a comparison or several parts: worth reading before SQL is written.
_COMPLEX_CUES = re.compile(
    r"\bbetween\b|\bamong\s+(?:\w+\s+){0,2}patients\b|\bat\s+least\b|\bwithin\s+the\s+first\b|\bsame\s+day\b|"
    r"\bconsecutive\b|\bcompar\w*\s+(?:\w+\s+){0,3}with\b|\bstratif|\badditionally\b|\bever\b|\bat\s+any\s+point\b|"
    r"\beach\b.*\bfor\s+each\b",
    re.IGNORECASE,
)
_READINGS: dict[tuple[str, str], str | None] = {}
_LOCK = threading.Lock()


def needs_understanding(question: str) -> bool:
    """True for a long or many-part question; a short one is clear enough already."""
    if os.getenv("SECUREQUERY_UNDERSTAND", "on").strip().lower() in {"off", "0", "false", "no"}:
        return False
    text = question or ""
    return len(text.split()) >= _MIN_WORDS or text.count(",") >= 3


def wants_reading(question: str) -> bool:
    """Whether the checklist step should run for this question (SECUREQUERY_UNDERSTAND: off = never, always = every
    question, anything else = the heuristic). A short question without a cohort, window, comparison or several parts
    is clear as it stands, so the extra model call is skipped. A follow-up is handled by the callers, which skip the
    step when there is conversation history."""
    setting = os.getenv("SECUREQUERY_UNDERSTAND", "on").strip().lower()
    if setting in {"off", "0", "false", "no"}:
        return False
    if setting == "always":
        return True
    text = question or ""
    return len(text.split()) >= _SIMPLE_WORDS or _COMPLEX_CUES.search(text) is not None


def understand_question(question: str, call: Callable[[str, str], str], owner: str = "") -> str | None:
    """Return the checklist, or None when it is not needed or the model could not produce one.

    `owner` keeps the SQL agent and the checker reading the question independently of each other."""
    if not wants_reading(question):
        return None
    # One time per question: every retry round and both agents reuse the same reading, so a retry only adds
    # its feedback sentence and never pays for this step again. The key holds the prompt too: an edited prompt reads again.
    key = (owner, question, hash(UNDERSTAND_SYSTEM))
    with _LOCK:
        if key in _READINGS:
            return _READINGS[key]
    failures = call_budget.memo()  # a failure is remembered for THIS question only: a later question tries again
    if key in failures:
        return None
    try:
        reading = (retry_after_build_race(lambda: call(UNDERSTAND_SYSTEM, question)) or "").strip()[:2000] or None
    except call_budget.BudgetExceeded:
        return None  # the question is out of calls or was cancelled: nothing to remember
    except Exception as error:  # the step is optional; the SQL step still runs
        logger.warning("UNDERSTAND | the reading failed (%s); the SQL step runs without it", type(error).__name__)
        failures[key] = None  # shortcut: per question only; a flaky service may succeed on the next question
        return None
    if reading is None:
        failures[key] = None  # an empty reply is not worth asking for again in the same question
        return None
    with _LOCK:
        if len(_READINGS) >= 64:
            _READINGS.pop(next(iter(_READINGS)))
        _READINGS[key] = reading  # only a reading that worked is kept for later questions
    return reading


def with_understanding(text: str, reading: str | None) -> str:
    """Append the checklist to a generation message."""
    if not reading:
        return text
    return (f"{text}\n\nYour reading of the question (the SQL must satisfy every line of it, and each "
            f"measure is its own output column):\n{reading}")
