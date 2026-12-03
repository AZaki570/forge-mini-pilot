"""Stream and query routes: error paths, the log tag shared with the chart stage, and stopping work nobody waits for."""
import importlib
import json
import threading
import time

import pytest

import api.main as main
from core import call_budget
from sql_agent.config import request_tag
from sql_agent.result_builder import build_error_final_result


def request(question="q"):
    return main.QueryRequest(dataset_id="d", question=question)


def events(generator):
    out = []
    for chunk in generator:
        if chunk.startswith("data: "):
            out.append(json.loads(chunk[6:]))
    return out


@pytest.fixture
def plain_stream(monkeypatch):
    """query_stream returns its generator itself, so a test can read it and close it like a client that left."""
    monkeypatch.setattr(main, "StreamingResponse", lambda iterator, **kwargs: iterator)
    monkeypatch.setattr(main, "_find_dataset", lambda req: object())
    monkeypatch.setattr(main, "_scoped", lambda mounted, scope: mounted)


def test_the_chart_stage_logs_under_the_tag_of_the_sql_stage(plain_stream, monkeypatch):
    seen = {}

    def sql_stage(req, mounted, on_status=None, **kwargs):
        seen["sql"] = request_tag.get()
        return build_error_final_result(question=req.question, error="x")

    def chart_stage(result, mounted=None, *, scoped=False):
        seen["chart"] = request_tag.get()
        return result

    monkeypatch.setattr(main, "_run_sql_agent_inner", lambda req, mounted, on_status=None, relaxing=False, splitting=False: sql_stage(req, mounted))
    monkeypatch.setattr(main, "_run_visualization_agent", chart_stage)
    out = events(main.query_stream(request()))
    assert out[-1]["type"] == "result"
    assert seen["sql"] and seen["sql"] == seen["chart"]


def test_query_route_gives_both_stages_one_tag(monkeypatch):
    seen = {}
    monkeypatch.setattr(main, "_find_dataset", lambda req: object())
    monkeypatch.setattr(main, "_scoped", lambda mounted, scope: mounted)
    monkeypatch.setattr(main, "_run_sql_agent_inner", lambda req, mounted, on_status=None, relaxing=False, splitting=False:
                        (seen.setdefault("sql", request_tag.get()), build_error_final_result(question=req.question, error="x"))[1])
    monkeypatch.setattr(main, "_run_visualization_agent",
                        lambda result, mounted=None, *, scoped=False: (seen.setdefault("chart", request_tag.get()), result)[1])
    main._query(request())
    assert seen["sql"] and seen["sql"] == seen["chart"]


def test_an_unexpected_dataset_error_is_an_error_event_not_a_dropped_stream(plain_stream, monkeypatch):
    def boom(req):
        raise KeyError("gone")

    monkeypatch.setattr(main, "_find_dataset", boom)
    out = events(main.query_stream(request()))
    assert out[-1]["type"] == "error" and "KeyError" in out[-1]["message"]


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_worker_that_dies_without_a_result_still_ends_in_an_event(plain_stream, monkeypatch):
    def dies(req, mounted, on_status=None, **kwargs):
        raise SystemExit  # not an Exception: the worker thread stops without storing a result

    monkeypatch.setattr(main, "_run_sql_agent", dies)
    out = events(main.query_stream(request()))
    assert out[-1]["type"] == "result"
    assert out[-1]["payload"]["result"]["status"] == "error"


def test_closing_the_stream_cancels_the_model_calls_of_the_running_question(plain_stream, monkeypatch):
    started, refused = threading.Event(), threading.Event()

    def slow(req, mounted, on_status=None, **kwargs):
        on_status("working")
        started.set()
        for _ in range(200):
            try:
                call_budget.spend()
            except call_budget.BudgetExceeded:
                refused.set()
                break
            time.sleep(0.02)
        return build_error_final_result(question=req.question, error="x")

    monkeypatch.setattr(main, "_run_sql_agent", slow)
    generator = main.query_stream(request())
    next(generator)  # "Running the SQL agent"
    next(generator)  # the first status line, so the worker is running
    assert started.wait(2)
    generator.close()  # the client went away
    assert refused.wait(3), "the running question kept spending model calls after the client left"


def test_budget_cancel_refuses_every_later_request():
    with call_budget.question_budget(5) as budget:
        call_budget.spend()
        budget.cancel()
        with pytest.raises(call_budget.BudgetExceeded):
            call_budget.spend()


def test_the_question_log_path_can_be_redirected(tmp_path, monkeypatch):
    import verification.weekly_summary as weekly

    target = tmp_path / "scratch.jsonl"
    monkeypatch.setenv("SECUREQUERY_QUESTION_LOG", str(target))
    reloaded = importlib.reload(weekly)
    try:
        assert reloaded.QUESTION_LOG == target
    finally:
        monkeypatch.delenv("SECUREQUERY_QUESTION_LOG")
        importlib.reload(weekly)
    assert weekly.QUESTION_LOG == weekly.DEFAULT_QUESTION_LOG


def test_cancelling_a_question_also_stops_the_budgets_of_its_parts():
    with call_budget.question_budget(10) as question:
        with call_budget.question_budget(10, share=False) as part:
            call_budget.spend()
            question.cancel()
            assert part is not question and part.cancelled
            with pytest.raises(call_budget.BudgetExceeded):
                call_budget.spend()


def test_log_tags_top_level_keeps_the_request_tag_a_relaxed_retry_keeps_it_and_a_part_gets_a_suffix(monkeypatch):
    from sql_agent.config import use_request_tag

    seen = []
    monkeypatch.setattr(main, "_run_sql_agent_inner", lambda req, mounted, on_status=None, relaxing=False, splitting=False: seen.append(request_tag.get()))
    with use_request_tag("abc123"):
        main._run_sql_agent("r", "m", None, False, False)  # the question itself
        main._run_sql_agent("r", "m", None, True, True)    # its relaxed retry
        main._run_sql_agent("r", "m", None, False, True)   # a part of a split question
    assert seen[0] == "abc123" and seen[1] == "abc123"
    assert seen[2].startswith("abc123.") and seen[2] != "abc123"
    seen.clear()
    main._run_sql_agent("r", "m", None, False, False)  # no request tag yet: a fresh one
    assert len(seen[0]) == 6


def test_a_question_that_runs_past_the_time_limit_ends_the_stream_and_stops_its_model_calls(plain_stream, monkeypatch):
    monkeypatch.setattr(main, "STREAM_KEEPALIVE_SECONDS", 0.05)
    monkeypatch.setenv("SECUREQUERY_QUESTION_TIMEOUT_SECONDS", "0.2")
    refused = threading.Event()

    def hangs(req, mounted, on_status=None, **kwargs):
        for _ in range(300):
            try:
                call_budget.spend()
            except call_budget.BudgetExceeded:
                refused.set()
                break
            time.sleep(0.02)
        return build_error_final_result(question=req.question, error="x")

    monkeypatch.setattr(main, "_run_sql_agent", hangs)
    out = events(main.query_stream(request()))
    assert out[-1]["type"] == "error" and "longer than" in out[-1]["message"]
    assert refused.wait(3)


def test_the_time_limit_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_QUESTION_TIMEOUT_SECONDS", "off")
    assert main._question_timeout() is None
    monkeypatch.setenv("SECUREQUERY_QUESTION_TIMEOUT_SECONDS", "30")
    assert main._question_timeout() == 30.0
    monkeypatch.delenv("SECUREQUERY_QUESTION_TIMEOUT_SECONDS")
    assert main._question_timeout() == 1200.0
