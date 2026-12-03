"""The backend scorer: outcome counts, the perfect fake run, and the CLI (real runs are refused)."""

import pytest

from sql_agent.state import CrossCheck, FinalResult
from verification.score_backend import ScoreReport, main, score
from verification.test.test_sql_side import make_final

ROWS = [
    {"id": "A", "question": "a", "gold_answer": "40"},
    {"id": "B", "question": "b", "gold_answer": "40"},
    {"id": "C", "question": "c", "gold_answer": "40"},
    {"id": "D", "question": "d", "gold_answer": "40"},
    {"id": "E", "question": "e", "gold_answer": "40"},
]


def agreed(value, rounds=1):
    final = make_final(["n"], [{"n": value}])
    final.metadata.cross_check = CrossCheck(status="agreed", rounds=rounds)
    return final


def disagreed():
    final = FinalResult(status="error", question="q", error="I couldn't verify this answer.")
    final.metadata = make_final(["n"], [{"n": 1}]).metadata
    final.metadata.cross_check = CrossCheck(status="disagreed", rounds=3)
    return final


RESULTS = {
    "A": agreed(40),
    "B": agreed(110, rounds=2),
    "C": disagreed(),
    "D": FinalResult(status="clarification_required", question="d", clarification_question="Which?"),
    "E": FinalResult(status="error", question="e", error="The request could not be completed (RuntimeError)."),
}


def test_counts_each_outcome():
    report = score(ROWS, lambda row: RESULTS[row["id"]])
    assert isinstance(report, ScoreReport)
    assert (report.total, report.correct, report.wrong, report.cannot_verify, report.clarify, report.errors) == (5, 1, 1, 1, 1, 1)
    assert report.mean_rounds == pytest.approx(2.0)  # rounds of A, B and C: (1 + 2 + 3) / 3
    outcomes = {item["id"]: item["outcome"] for item in report.per_question}
    assert outcomes == {"A": "correct", "B": "wrong", "C": "cannot_verify", "D": "clarify", "E": "error"}


def test_fake_run_is_perfect():
    from verification.benchmark_runner import fake_run_question, load_benchmark
    rows = load_benchmark()
    report = score(rows, fake_run_question())
    assert report.correct == len(rows) == 15
    assert report.wrong == 0


def test_cli_prints_score(capsys):
    assert main(["--fake"]) == 0
    assert "Score: 15/15 correct, 0 wrong, 0 can't verify, 0 clarify, mean rounds 1.0" in capsys.readouterr().out


def test_cli_refuses_real_runs_for_now(capsys):
    assert main([]) == 2
    assert "--fake" in capsys.readouterr().out
