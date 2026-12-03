"""The question log: one JSON line per question with no answers or rows, failures never break an answer, weekly summary counts, and the log file is git-ignored."""

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import api.main as main
from api.main import QueryRequest
from api.test_cross_check_route import GOLD, QUESTION, fake_llm, mounted  # noqa: F401  (fixture)
from sql_agent.state import CrossCheck, FinalResult
from verification.question_log import log_question
from verification.test.test_sql_side import make_final
from verification.weekly_summary import summarize

REPO_ROOT = Path(__file__).resolve().parents[3]
FIELDS = {"time", "dataset_id", "question", "status", "cross_check", "rounds", "task_type"}


def agreed_result():
    result = make_final(["n"], [{"n": 40}])
    result.metadata.cross_check = CrossCheck(status="agreed", rounds=1)
    return result


def test_log_has_no_answers_or_rows(tmp_path):
    path = tmp_path / "log.jsonl"
    log_question(path, dataset_id="synthetic", question="How many patients?", result=agreed_result())
    line = json.loads(path.read_text())
    assert set(line) == FIELDS
    assert line["status"] == "success" and line["cross_check"] == "agreed" and line["rounds"] == 1
    assert "40" not in json.dumps({key: value for key, value in line.items() if key != "time"})  # the answer was 40


def test_query_logs_every_question(mounted, monkeypatch, tmp_path):  # noqa: F811
    path = tmp_path / "log.jsonl"
    monkeypatch.setattr(main, "QUESTION_LOG", path)
    monkeypatch.setattr(main, "checker_llm", lambda provider: fake_llm(GOLD))
    main.query(QueryRequest(dataset_id="synthetic", question=QUESTION))
    main.query(QueryRequest(dataset_id="synthetic", question=QUESTION))
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [line["question"] for line in lines] == [QUESTION, QUESTION]
    assert all(line["cross_check"] == "agreed" for line in lines)


def test_logging_failure_never_breaks_an_answer(mounted, monkeypatch):  # noqa: F811
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(main, "log_question", broken)
    monkeypatch.setattr(main, "checker_llm", lambda provider: fake_llm(GOLD))
    result = main.query(QueryRequest(dataset_id="synthetic", question=QUESTION)).result
    assert result.metadata.cross_check.status == "agreed"


def test_summary_counts_outcomes_and_repeats(tmp_path):
    path = tmp_path / "log.jsonl"
    disagreed = FinalResult(status="error", question="q", error="I couldn't verify this answer.")
    disagreed.metadata = agreed_result().metadata
    disagreed.metadata.cross_check = CrossCheck(status="disagreed", rounds=3)
    clarify = FinalResult(status="clarification_required", question="q", clarification_question="Which?")
    for question, result in [("How many ventilated?", agreed_result()), ("how many VENTILATED? ", agreed_result()),
                             ("Mean age?", disagreed), ("Rate by ward", clarify)]:
        log_question(path, dataset_id="synthetic", question=question, result=result)

    summary = summarize(path, since=datetime.now(timezone.utc) - timedelta(days=7))
    assert summary["questions"] == 4
    assert summary["by_outcome"] == {"agreed": 2, "disagreed": 1, "clarify": 1}
    assert summary["most_asked"][0] == ("how many ventilated?", 2)


def test_summary_ignores_older_questions(tmp_path):
    path = tmp_path / "log.jsonl"
    log_question(path, dataset_id="synthetic", question="old", result=agreed_result())
    assert summarize(path, since=datetime.now(timezone.utc) + timedelta(minutes=1))["questions"] == 0


def test_question_log_is_git_ignored():
    check = subprocess.run(["git", "check-ignore", "-q", "backend/question_log.jsonl"], cwd=REPO_ROOT)
    assert check.returncode == 0
