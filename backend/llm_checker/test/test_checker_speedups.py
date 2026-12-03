"""The checker skips its own review call when nothing looks suspicious, and does not re-run an answer it already rejected."""
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from llm_checker import agent  # noqa: E402
from llm_checker.agent import check_question  # noqa: E402

QUESTION = "How many patients are there?"
GOOD_SQL = "SELECT COUNT(DISTINCT patient_id) AS patients FROM patients"
OTHER_SQL = "SELECT COUNT(DISTINCT patient_id) AS n_patients FROM patients"
OK = {"status": "success", "rows": [{"patients": 100}], "columns": ["patients"], "truncated": False}


def candidate(sql=GOOD_SQL):
    return json.dumps({"analysis": "x", "status": "candidate", "sql": sql, "grain": "patients", "unit": "patients",
                       "assumptions": [], "clarification_question": None, "key_columns": [], "n_column": None})


class Model:
    """Answers GENERATE with the next scripted SQL and REVIEW with a scripted verdict; counts both."""

    def __init__(self, sqls, verdicts=()):
        self.sqls, self.verdicts = list(sqls), list(verdicts)
        self.generated, self.reviewed, self.messages = 0, 0, []

    def __call__(self, system, user):
        if system == agent.REVIEW:
            self.reviewed += 1
            approved = self.verdicts.pop(0) if self.verdicts else True
            return json.dumps({"approved": approved, "feedback": "" if approved else "wrong denominator"})
        self.generated += 1
        self.messages.append(json.loads(user))
        return candidate(self.sqls.pop(0) if len(self.sqls) > 1 else self.sqls[0])


@pytest.fixture(autouse=True)
def default_mode(monkeypatch):
    monkeypatch.delenv("SECUREQUERY_CHECKER_REVIEW", raising=False)


def run(model, execution=OK, **kwargs):
    with patch("llm_checker.agent.run_sql", return_value=execution) as run_sql:
        result = check_question(QUESTION, model, max_attempts=kwargs.pop("max_attempts", 3), **kwargs)
    return result, run_sql


def stages(result):
    return [(d["stage"], d.get("feedback")) for d in result.diagnostics if d["stage"] == "self_review"]


def test_auto_skips_the_review_on_a_clean_first_candidate():
    model = Model([GOOD_SQL])
    result, _ = run(model)
    assert result.status == "completed" and model.generated == 1 and model.reviewed == 0
    assert ("self_review", "review skipped: guards passed") in stages(result)


def test_auto_reviews_a_candidate_the_validator_repaired():
    model = Model([GOOD_SQL])
    result, _ = run(model, execution={**OK, "sql": GOOD_SQL + " "})
    assert result.status == "completed" and model.reviewed == 1


def test_auto_reviews_an_empty_table():
    model = Model([GOOD_SQL])
    result, _ = run(model, execution={**OK, "rows": []})
    assert result.status == "completed" and model.reviewed == 1


def test_auto_reviews_after_a_failed_attempt():
    model = Model([GOOD_SQL, OTHER_SQL])
    answers = [{"status": "error", "stage": "semantic", "error": "Column could not be resolved"}, OK]
    with patch("llm_checker.agent.run_sql", side_effect=answers):
        result = check_question(QUESTION, model, max_attempts=3)
    assert result.status == "completed" and result.attempts == 2 and model.generated == 2
    assert model.reviewed == 1  # the retry is reviewed


def test_a_veto_after_the_execution_sends_the_candidate_back():
    model = Model([GOOD_SQL, OTHER_SQL], verdicts=[False, True])
    # an empty first table is suspicious, so it is reviewed; the veto makes the checker try again
    answers = [{**OK, "rows": []}, OK]
    with patch("llm_checker.agent.run_sql", side_effect=answers):
        result = check_question(QUESTION, model, max_attempts=3)
    assert model.generated == 2 and result.status == "completed" and result.attempts == 2
    assert "wrong denominator" in model.messages[1]["feedback"]


def test_always_reviews_every_candidate(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_CHECKER_REVIEW", "always")
    model = Model([GOOD_SQL])
    result, _ = run(model)
    assert result.status == "completed" and model.reviewed == 1


def test_review_first_true_from_a_caller_means_always():
    model = Model([GOOD_SQL])
    result, _ = run(model, review_first=True)
    assert model.reviewed == 1 and result.status == "completed"


def test_off_never_reviews_even_after_a_failure(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_CHECKER_REVIEW", "off")
    model = Model([GOOD_SQL, OTHER_SQL])
    answers = [{"status": "error", "stage": "semantic", "error": "bad"}, OK]
    with patch("llm_checker.agent.run_sql", side_effect=answers):
        result = check_question(QUESTION, model, max_attempts=3)
    assert result.status == "completed" and model.reviewed == 0


def test_retry_mode_keeps_the_old_default(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_CHECKER_REVIEW", "retry")
    model = Model([GOOD_SQL])
    result, _ = run(model)
    assert model.reviewed == 0 and ("self_review", "skipped on the first attempt") in stages(result)


def test_an_identical_retry_gets_a_stricter_message_then_stops():
    model = Model([GOOD_SQL])
    failing = {"status": "error", "stage": "execution", "error": "Binder Error: nope"}
    with patch("llm_checker.agent.run_sql", return_value=failing) as run_sql:
        result = check_question(QUESTION, model, max_attempts=5)
    # attempt 1 runs and fails, attempt 2 repeats (stricter message), attempt 3 repeats again: stop, SQL ran once
    assert run_sql.call_count == 1
    assert model.generated == 3 and result.status == "cannot_verify" and result.attempts == 3
    assert "same SQL, which was rejected for" in model.messages[2]["feedback"]  # asked for the third time
    assert "Binder Error: nope" in result.reason


def test_a_different_retry_after_a_repeat_warning_continues():
    model = Model([GOOD_SQL, GOOD_SQL, OTHER_SQL])
    answers = [{"status": "error", "stage": "execution", "error": "Binder Error: nope"}, OK]
    with patch("llm_checker.agent.run_sql", side_effect=answers) as run_sql:
        result = check_question(QUESTION, model, max_attempts=5)
    assert result.status == "completed" and run_sql.call_count == 2 and model.generated == 3


def test_layout_and_case_do_not_hide_a_repeat():
    model = Model([GOOD_SQL, "select count(distinct patient_id)   as PATIENTS\nfrom patients"])
    failing = {"status": "error", "stage": "execution", "error": "Binder Error: nope"}
    with patch("llm_checker.agent.run_sql", return_value=failing) as run_sql:
        check_question(QUESTION, model, max_attempts=2)
    assert run_sql.call_count == 1
