"""Verdict categories and per-side feedback: precise about the kind of difference, never a value or a label."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from forge.brief import dataset_facts  # noqa: E402
from forge.contracts import Attempt, AgentReply, RunResult  # noqa: E402
from forge.referee import referee  # noqa: E402
from forge.tests.test_tables import table_attempt  # noqa: E402
from forge.tests.conftest import df, dictionary, columns  # noqa: E402,F401
from verification.cross_check import side_feedback, CLINICIAN_REASONS  # noqa: E402
from verification.explain import EXPLANATIONS, SUGGESTIONS, clean_reason, method_report, round_report  # noqa: E402

SIX = [{"diagnosis": f"SECRETGROUP{i}", "n": 10 + i, "pct": 41.5 + i} for i in range(6)]
THREE = SIX[:3]


@pytest.fixture
def facts(df, columns):
    return dataset_facts(df, columns)


def test_different_number_of_groups_is_its_own_category_even_when_units_differ(facts):
    writer = table_attempt("writer", SIX, unit="patients")
    checker = table_attempt("checker", THREE, unit="days")
    verdict = referee(writer, checker, facts)
    assert verdict.category == "groups"
    assert "left out" in verdict.reason and "6" in verdict.reason and "3" in verdict.reason
    assert "SECRETGROUP" not in verdict.reason + verdict.feedback
    assert "filter" in verdict.feedback and "left out" in CLINICIAN_REASONS["groups"]


def test_disjoint_same_size_groups_still_use_the_groups_category(facts):
    other = [{**row, "diagnosis": f"OTHER{i}", "n": row["n"] + i + 1} for i, row in enumerate(THREE)]
    verdict = referee(table_attempt("writer", THREE), table_attempt("checker", other), facts)
    assert verdict.category == "groups"


def test_feedback_names_the_kind_of_difference_and_leaks_nothing(facts):
    writer = table_attempt("writer", SIX)
    checker = table_attempt("checker", THREE)
    verdict = referee(writer, checker, facts)
    text = side_feedback(verdict, writer, checker)
    assert "more rows" in text and "filter" in text
    other = side_feedback(verdict, checker, writer)
    assert "fewer rows" in other
    for leaked in ("SECRETGROUP", "41.5", "pct"):
        assert leaked not in text + other


def test_scale_and_missing_measure_are_called_out(facts):
    writer = [{"diagnosis": "A", "n": 5, "rate": 0.4}]
    checker = [{"diagnosis": "A", "n": 5, "rate": 40.0, "avg": 3.2}]
    w, c = table_attempt("writer", writer), table_attempt("checker", checker)
    verdict = referee(w, c, facts)
    text = side_feedback(verdict, w, c)
    assert "0 to 1 fraction" in text and "multiply by 100" in text
    assert "measure the other result reports is missing" in text
    assert "0.4" not in text and "3.2" not in text


def test_clean_reason_never_ends_mid_sentence():
    raw = "The candidate groups by diagnosis but the self-review found that the cohort filter for ventilated patients was dropped in the second CTE so the result is wr"
    assert clean_reason(raw) == "it could not produce a usable result."
    assert clean_reason("The grain is wrong. It then continued with more text that was cut o") == "The grain is wrong."
    assert clean_reason("No usable rows") == "No usable rows"


def test_failed_checker_shows_clean_reason_and_raw_only_in_debug(monkeypatch):
    raw = "SQL checker: The self-review rejected the draft because the filter was missing. It also said the join dropped a"
    failed = Attempt(agent="checker", reply=AgentReply(code="select 1", unit="value"),
                     run=RunResult(ok=False, error=raw[:300]), columns_in_code=[])
    monkeypatch.delenv("SECUREQUERY_DEBUG", raising=False)
    detail = method_report(failed, "sql_check").detail
    assert detail == "SQL checker: The self-review rejected the draft because the filter was missing."
    assert "raw" not in detail and "dropped a" not in detail
    monkeypatch.setenv("SECUREQUERY_DEBUG", "on")
    assert "[raw:" in method_report(failed, "sql_check").detail


def test_round_report_names_group_counts_only(facts):
    w, c = table_attempt("writer", SIX), table_attempt("checker", THREE)
    summary = round_report(1, "groups", w, c, "SQL checker").summary
    assert "6 rows" in summary and "3 rows" in summary and "SECRETGROUP" not in summary
