"""Token-loop guards: with fake models that always fail or always disagree, every run must stop, and the number of
model calls must stay inside the per-question budget. No real model is called."""
import json
import threading
import time
import types
from pathlib import Path

import pandas as pd
import pytest

from core import call_budget
from llm_checker.agent import GENERATE
from verification.cross_check import cross_check
from verification.llm_checker_side import LlmSqlChecker
from verification.test.test_sql_side import VENT_SQL, make_final

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
QUESTION = "How many patients were on mechanical ventilation at any point during their ICU stay?"
WRONG_SQL = "SELECT COUNT(DISTINCT patient_id) AS n FROM patients WHERE mechanical_ventilation = 0"
LIMIT = 24


@pytest.fixture(scope="module")
def frame():
    return pd.read_csv(DATA_DIR / "icu_synthetic_patient_days.csv")


@pytest.fixture(scope="module")
def dictionary():
    return pd.read_csv(DATA_DIR / "data_dictionary.csv")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_CROSS_CHECK_STOP_REPEATS", "off")  # worst case: no early stop on repeats
    monkeypatch.setenv("SECUREQUERY_CHECKER_SPEC", "off")
    monkeypatch.setenv("SECUREQUERY_MAX_MODEL_CALLS", str(LIMIT))


class Counter:
    """A fake model that spends from the budget like the real chat models do, and counts what it was asked."""

    def __init__(self, reply):
        self.reply, self.calls, self.lock = reply, 0, threading.Lock()

    def __call__(self, system, user):
        call_budget.spend()
        with self.lock:
            self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply(system, user) if callable(self.reply) else self.reply


def writer(per_run_calls, counter=None, sql=VENT_SQL):
    """A fake SQL agent that costs `per_run_calls` model calls per round and always gives 40."""
    runs = {"n": 0}

    def run(feedback):
        runs["n"] += 1
        for _ in range(per_run_calls):
            call_budget.spend()
            if counter:
                counter.calls += 1
        return make_final(["n"], [{"n": 40}], sql=sql)

    run.runs = runs
    return run


def run(frame, dictionary, model, per_run_calls=3):
    counter = Counter(model)
    w = writer(per_run_calls, counter)
    with call_budget.question_budget() as budget:
        result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=w, checker=LlmSqlChecker(counter))
    return result, budget, counter, w


def candidate(sql):
    return {"analysis": "x", "status": "candidate", "sql": sql, "grain": "patient", "unit": "patients"}


def answers(system, user):
    return json.dumps(candidate(WRONG_SQL)) if system == GENERATE else json.dumps({"approved": True, "feedback": ""})


@pytest.mark.parametrize("name,model", [
    ("malformed_json", "not json at all {{"),
    ("empty_reply", ""),
    ("always_429", RuntimeError("429 rate limit")),
    ("same_wrong_sql", answers),
])
def test_a_checker_that_never_succeeds_stops_inside_the_budget(frame, dictionary, name, model):
    result, budget, counter, w = run(frame, dictionary, model)
    assert result is not None
    assert w.runs["n"] <= 3  # at most max_rounds writer runs
    assert budget.total_calls <= LIMIT, (name, budget.total_calls)
    print(f"{name}: writer runs={w.runs['n']} total model calls={budget.total_calls}")


def test_a_hungry_writer_is_cut_off_by_the_budget_not_by_luck(frame, dictionary):
    result, budget, counter, w = run(frame, dictionary, answers, per_run_calls=20)
    assert budget.total_calls <= LIMIT
    assert result is not None


def test_cancelled_question_makes_no_further_calls(frame, dictionary):
    counter = Counter(answers)
    with call_budget.question_budget() as budget:
        budget.cancel()
        result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer(3, counter),
                             checker=LlmSqlChecker(counter))
    assert counter.calls == 0 and result is not None


def test_pandas_checker_path_is_bounded(frame, dictionary):
    """The default pandas checker: one writer and one checker call per round, three rounds at most."""
    from forge.agents import make_checker, make_writer
    seen = []

    def llm(system, user):
        call_budget.spend()
        seen.append(1)
        return "garbage"

    with call_budget.question_budget() as budget:
        result = cross_check(QUESTION, frame=frame, dictionary=dictionary,
                             run_sql_agent=lambda fb: (llm("w", "q"), make_final(["n"], [{"n": 40}], sql=VENT_SQL))[1],
                             checker=make_checker(llm))
    assert len(seen) <= 6 and budget.total_calls <= 6
    assert result is not None


# --- a split question: one shared budget, a floor per part -------------------------------------------------------

def hungry_part(spent):
    """A part that keeps asking for model calls until the budget refuses, recording how many it got."""
    def run(piece, status=None):
        got = 0
        try:
            while got < 1000:
                call_budget.spend()
                got += 1
        except call_budget.BudgetExceeded:
            pass
        spent[piece] = got
        return make_final(["n"], [{"n": 1}])
    return run


def test_the_parts_of_a_split_question_share_one_budget_of_forty(monkeypatch):
    import api.main as main

    monkeypatch.setenv("SECUREQUERY_SPLIT_PARALLEL", "off")  # sequential: the first part tries to take everything
    spent = {}
    with call_budget.question_budget() as budget:
        main._answer_parts(["part a", "part b"], hungry_part(spent))
    assert budget.total_calls <= 40, budget.total_calls
    assert spent["part b"] >= call_budget.PART_FLOOR  # the first part could not starve the second
    assert spent["part a"] + spent["part b"] == budget.total_calls


def test_a_failure_triggered_split_still_gives_each_part_its_floor(monkeypatch):
    import api.main as main

    monkeypatch.setenv("SECUREQUERY_SPLIT_PARALLEL", "off")
    spent = {}
    with call_budget.question_budget() as budget:
        for _ in range(24):
            call_budget.spend()  # the whole question used its own 24 calls and failed
        with pytest.raises(call_budget.BudgetExceeded):
            call_budget.spend()
        main._answer_parts(["part a", "part b"], hungry_part(spent))
    assert spent["part a"] >= call_budget.PART_FLOOR and spent["part b"] >= call_budget.PART_FLOOR
    assert budget.total_calls <= 40


def test_parallel_parts_never_exceed_the_shared_total():
    import api.main as main

    spent = {}
    with call_budget.question_budget() as budget:
        main._answer_parts(["part a", "part b"], hungry_part(spent))
    assert budget.total_calls <= 40 and min(spent.values()) >= call_budget.PART_FLOOR


def test_the_split_limit_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_MAX_MODEL_CALLS_SPLIT", "0")
    assert call_budget.configured_split_limit() is None
    monkeypatch.setenv("SECUREQUERY_MAX_MODEL_CALLS_SPLIT", "30")
    assert call_budget.configured_split_limit() == 30


def test_a_failed_second_request_after_a_cut_off_reply_does_not_reissue_the_first(monkeypatch):
    """The cut-off retry sits outside the transient retry: a 503 on the second request retries that request only."""
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langchain_openai import AzureChatOpenAI

    from sql_agent import agent as sql_agent

    monkeypatch.setenv("SECUREQUERY_MODEL_MAX_RETRIES", "1")
    monkeypatch.setenv("SECUREQUERY_MODEL_RETRY_SECONDS", "0")
    seen = []

    def fake_generate(self, *args, **kwargs):
        seen.append(kwargs.get("max_completion_tokens"))
        if kwargs.get("max_completion_tokens"):
            raise RuntimeError("503 service unavailable")
        message = AIMessage(content="x", response_metadata={"finish_reason": "length"})
        return ChatResult(generations=[ChatGeneration(message=message, generation_info={"finish_reason": "length"})])

    monkeypatch.setattr(AzureChatOpenAI, "_generate", fake_generate)
    model = sql_agent._azure_chat_class()(
        azure_deployment="d", azure_endpoint="https://x.openai.azure.com", api_version="2024-12-01-preview",
        api_key="k", max_tokens=1000,
    )
    with pytest.raises(Exception):
        model._generate([])
    assert seen.count(None) == 1  # the first (cut-off) request went out once, whatever happened to the second


def test_the_referees_hint_reaches_every_checker_attempt():
    from llm_checker.agent import check_question

    sent = []

    def model(system, user):
        if system == GENERATE:
            sent.append(json.loads(user).get("feedback", ""))
            return json.dumps(candidate("SELECT COUNT(*) AS n FROM patients"))  # a day count: the grain guard rejects it
        return json.dumps({"approved": True, "feedback": ""})

    check_question(QUESTION, model, max_attempts=3, feedback="the two methods counted different groups")
    assert len(sent) >= 2
    assert all("different groups" in text for text in sent)  # the retry's own problem is added, the hint stays


# --- the two routes, the routing check, the form replies and the early stop ------------------------------------------

def _api_stage_fakes(monkeypatch, calls):
    import api.main as main

    def inner(req, mounted, on_status=None, relaxing=False, splitting=False):
        call_budget.spend()
        calls.append(call_budget.current())
        return make_final(["n"], [{"n": 40}], sql=VENT_SQL)

    monkeypatch.setattr(main, "_find_dataset", lambda req: object())
    monkeypatch.setattr(main, "_scoped", lambda mounted, scope: mounted)
    monkeypatch.setattr(main, "_run_sql_agent_inner", inner)
    monkeypatch.setattr(main, "_run_visualization_agent", lambda result, mounted=None, *, scoped=False: result)
    monkeypatch.setattr(main, "StreamingResponse", lambda iterator, **kwargs: iterator)
    return main


def test_the_query_route_and_the_stream_route_give_the_same_answer_with_one_budget_each(monkeypatch):
    calls = []
    main = _api_stage_fakes(monkeypatch, calls)
    request = main.QueryRequest(dataset_id="d", question=QUESTION)
    plain = main._query(request).model_dump(mode="json")
    streamed = [json.loads(chunk[6:]) for chunk in main.query_stream(request) if chunk.startswith("data: ")]
    final = streamed[-1]
    assert final["type"] == "result" and final["payload"]["result"] == plain["result"]
    assert len(calls) == 2 and calls[0].total_calls == calls[1].total_calls == 1  # one budget per question on both routes


def test_the_routing_check_runs_once_per_question_not_per_part(monkeypatch):
    import api.main as main

    asked = []
    monkeypatch.setattr(main, "_general_answer_if_not_a_data_question", lambda *a, **k: asked.append(1))
    monkeypatch.setattr(main, "get_active_model_provider", lambda: "azure")
    monkeypatch.setattr(main, "get_model_selection_status", lambda provider: {"configured": True})
    monkeypatch.setattr(main, "forge_enabled", lambda: True)  # stops right after the routing check
    monkeypatch.setattr(main, "run_forge_pipeline", lambda *a, **k: make_final(["n"], [{"n": 1}]))
    request = main.QueryRequest(dataset_id="d", question="How many patients?")
    with call_budget.question_budget():
        for part in (False, True, True):
            main._run_sql_agent_inner(request, types.SimpleNamespace(frame=None, dictionary=None), None, False, part)
    assert len(asked) == 1


def test_a_failed_reading_is_remembered_for_its_question_only(monkeypatch):
    from question import understanding

    monkeypatch.setenv("SECUREQUERY_UNDERSTAND", "always")
    understanding._READINGS.clear()
    seen = []

    def flaky(system, user):
        seen.append(1)
        raise RuntimeError("service hiccup")

    with call_budget.question_budget():
        assert understanding.understand_question("some question", flaky, owner="t") is None
        assert understanding.understand_question("some question", flaky, owner="t") is None
    assert len(seen) == 1  # no second paid call inside the same question
    with call_budget.question_budget():
        assert understanding.understand_question("some question", lambda s, u: "a reading", owner="t") == "a reading"
        assert understanding.understand_question("some question", flaky, owner="t") == "a reading"  # kept: it worked
    assert len(seen) == 1


def test_an_identical_checker_form_request_is_answered_from_the_first_reply(monkeypatch):
    from sql_agent.tools.database import use_dataset
    from verification.llm_checker_side import spec_check_result

    seen = []

    def model(system, user):
        seen.append(1)
        return '{"fits": false}'

    question = ("Among patients who stayed at least three days, compare mortality for patients on mechanical ventilation, "
                "by sex, and report the average length of stay for each group")
    frame = pd.read_csv(DATA_DIR / "icu_synthetic_patient_days.csv")
    with call_budget.question_budget(), use_dataset(frame, pd.read_csv(DATA_DIR / "data_dictionary.csv")):
        spec_check_result(question, frame, model)
        spec_check_result(question, frame, model)
    assert len(seen) <= 1


def test_a_writer_that_failed_for_good_stops_the_checker_from_spending(frame, dictionary):
    """When the SQL agent errors, the checker's later model calls are refused and the run does not wait for it."""
    from sql_agent.result_builder import build_error_final_result

    started, release = threading.Event(), threading.Event()
    counter = Counter(answers)

    def slow_model(system, user):
        started.set()
        release.wait(5)  # the checker is mid-call when the writer fails
        return counter(system, user)

    def failing_writer(feedback):
        started.wait(5)
        return build_error_final_result(question=QUESTION, error="the SQL agent could not answer")

    t0 = time.monotonic()
    with call_budget.question_budget():
        result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=failing_writer,
                             checker=LlmSqlChecker(slow_model))
    waited = time.monotonic() - t0
    release.set()
    assert result is not None and waited < 3  # it did not wait for the checker's slow call
    time.sleep(0.3)
    assert counter.calls <= 1  # at most the call that was already in flight
