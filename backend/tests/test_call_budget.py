"""The per-question model-call budget, the stop on a repeated failure, and the Azure reply cap."""
import threading
import types

import pandas as pd
import pytest

from core import call_budget
from core import shared_context as sc
from core.call_budget import BudgetExceeded, question_budget, spend
from forge.contracts import AgentReply
from sql_agent.callbacks import BudgetGuard
from verification.cross_check import cross_check
from verification.test.test_cross_check import (
    GOLD, QUESTION, VENT_40, WRONG, checker_returning, dictionary, frame, sql_agent_changing, sql_agent_returning,
)


# --- the counter -----------------------------------------------------------------------------------------------

def test_the_call_over_the_limit_is_refused_before_it_is_made():
    made = []
    with question_budget(3) as budget:
        for _ in range(3):
            spend()
            made.append(1)
        with pytest.raises(BudgetExceeded):
            spend()
        assert budget.used == 3 and budget.tripped and call_budget.exhausted()
    assert len(made) == 3


def test_no_budget_means_no_limit_and_zero_or_off_is_unlimited(monkeypatch):
    for _ in range(100):
        spend()  # nothing active: a no-op
    with question_budget(0):
        for _ in range(100):
            spend()
    monkeypatch.setenv("SECUREQUERY_MAX_MODEL_CALLS", "off")
    assert call_budget.configured_limit() is None
    monkeypatch.setenv("SECUREQUERY_MAX_MODEL_CALLS", "0")
    assert call_budget.configured_limit() is None
    monkeypatch.setenv("SECUREQUERY_MAX_MODEL_CALLS", "7")
    assert call_budget.configured_limit() == 7
    monkeypatch.setenv("SECUREQUERY_MAX_MODEL_CALLS", "nonsense")
    assert call_budget.configured_limit() == call_budget.DEFAULT_LIMIT == 24
    monkeypatch.delenv("SECUREQUERY_MAX_MODEL_CALLS")
    assert call_budget.configured_limit() == 24


def test_the_budget_is_shared_by_threads_that_run_in_the_questions_context():
    refused = []
    with question_budget(6) as budget:
        def worker():
            for _ in range(5):
                try:
                    spend()
                except BudgetExceeded:
                    refused.append(1)

        threads = [threading.Thread(target=call_budget.bind(worker)) for _ in range(2)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert budget.used == 6 and len(refused) == 4


def test_a_thread_without_the_context_is_not_counted():
    with question_budget(1) as budget:
        thread = threading.Thread(target=lambda: [spend() for _ in range(5)])
        thread.start()
        thread.join()
        assert budget.used == 0


def test_a_nested_budget_is_shared_unless_asked_not_to():
    with question_budget(5) as outer:
        spend()
        with question_budget() as inner:
            assert inner is outer
            spend()
        with question_budget(2, share=False) as fresh:
            assert fresh is not outer
        assert outer.used == 2
    assert call_budget.current() is None


def test_the_chat_model_callback_counts_every_request_and_stops_the_next_one():
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    model = FakeListChatModel(responses=["a", "b", "c"], callbacks=[BudgetGuard()])
    with question_budget(2) as budget:
        model.invoke("one")
        model.invoke("two")
        with pytest.raises(BudgetExceeded):
            model.invoke("three")
        assert budget.used == 2
    model.invoke("outside a budget is free")


# --- the cross-check -------------------------------------------------------------------------------------------

def test_a_budget_that_runs_out_ends_the_check_with_a_clean_message_and_no_more_rounds(frame, dictionary):
    seen = []

    def writer(feedback):
        seen.append(feedback)
        spend()  # the SQL agent's model call
        return VENT_40

    def checker(question, brief, feedback):
        spend()
        return WRONG

    with question_budget(3):
        result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer, checker=checker)
    assert result.status == "error" and result.error == call_budget.BUDGET_MESSAGE
    cross = result.metadata.cross_check
    assert cross.status == "disagreed" and cross.category == "failed_run" and cross.explanation == call_budget.BUDGET_MESSAGE
    assert cross.rounds == 2 and len(seen) == 2  # round 1 used 2 calls, round 2 ran out; no round 3


def test_a_budget_hit_inside_the_checker_alone_still_withholds_the_answer(frame, dictionary):
    def checker(question, brief, feedback):
        spend()
        spend()
        return GOLD

    with question_budget(1):
        result = cross_check(QUESTION, frame=frame, dictionary=dictionary,
                             run_sql_agent=sql_agent_returning(VENT_40), checker=checker)
    assert result.status == "error" and result.metadata.cross_check.explanation == call_budget.BUDGET_MESSAGE
    assert result.data is None


def test_without_a_budget_the_check_is_unchanged(frame, dictionary):
    result = cross_check(QUESTION, frame=frame, dictionary=dictionary,
                         run_sql_agent=sql_agent_returning(VENT_40), checker=checker_returning(GOLD))
    assert result.metadata.cross_check.status == "agreed"


# --- the repeated failure ----------------------------------------------------------------------------------------

def test_the_same_failure_twice_in_a_row_skips_the_last_round(frame, dictionary, monkeypatch):
    monkeypatch.delenv("SECUREQUERY_CROSS_CHECK_STOP_REPEATS", raising=False)
    seen = []
    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=sql_agent_changing(VENT_40, seen),
                         checker=checker_returning(WRONG))
    assert result.metadata.cross_check.rounds == 2 and len(seen) == 2
    assert result.metadata.cross_check.status == "disagreed" and result.status == "error"


def test_turning_the_stop_off_runs_all_three_rounds(frame, dictionary, monkeypatch):
    monkeypatch.setenv("SECUREQUERY_CROSS_CHECK_STOP_REPEATS", "off")
    seen = []
    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=sql_agent_changing(VENT_40, seen),
                         checker=checker_returning(WRONG))
    assert result.metadata.cross_check.rounds == 3 and len(seen) == 3


def test_a_different_failure_in_round_two_keeps_going(frame, dictionary, monkeypatch):
    monkeypatch.delenv("SECUREQUERY_CROSS_CHECK_STOP_REPEATS", raising=False)
    crash = RuntimeError("checker down")
    seen = []
    # round 1: the checker's code fails to run (failed_run); round 2: it runs but disagrees (values); round 3 runs
    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=sql_agent_changing(VENT_40, seen),
                         checker=checker_returning(crash, WRONG, WRONG))
    assert result.metadata.cross_check.rounds == 3


def test_a_first_round_failure_that_then_agrees_is_unchanged(frame, dictionary, monkeypatch):
    monkeypatch.delenv("SECUREQUERY_CROSS_CHECK_STOP_REPEATS", raising=False)
    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=sql_agent_changing(VENT_40),
                         checker=checker_returning(WRONG, GOLD))
    assert result.metadata.cross_check.status == "agreed" and result.metadata.cross_check.rounds == 2


# --- Azure -------------------------------------------------------------------------------------------------------

def test_the_azure_reply_cap_defaults_to_8192_and_can_be_switched_off(monkeypatch):
    monkeypatch.delenv("AZURE_MAX_COMPLETION_TOKENS", raising=False)
    assert sc.azure_max_completion_tokens() == 8192
    monkeypatch.setenv("AZURE_MAX_COMPLETION_TOKENS", "3000")
    assert sc.azure_max_completion_tokens() == 3000
    for off in ("off", "0", "none", "unlimited"):
        monkeypatch.setenv("AZURE_MAX_COMPLETION_TOKENS", off)
        assert sc.azure_max_completion_tokens() is None
    monkeypatch.setenv("AZURE_MAX_COMPLETION_TOKENS", "banana")
    assert sc.azure_max_completion_tokens() == 8192


def test_a_checker_reply_cut_off_by_the_cap_is_asked_for_again_with_double_the_room(monkeypatch):
    import sys

    from llm_checker import provider
    from llm_checker.agent import Candidate, GENERATE

    sc.reset_reasoning_rejected()
    monkeypatch.delenv("AZURE_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("AZURE_MAX_COMPLETION_TOKENS", raising=False)
    monkeypatch.setenv("CHECKER_PROVIDER", "azure")
    monkeypatch.setenv("CHECKER_AZURE_ENDPOINT", "https://x.openai.azure.com")
    monkeypatch.setenv("CHECKER_AZURE_API_KEY", "k")
    monkeypatch.setenv("CHECKER_AZURE_DEPLOYMENT", "d")
    caps = []

    class Completions:
        def parse(self, **kwargs):
            caps.append(kwargs["max_completion_tokens"])
            first = len(caps) == 1
            message = types.SimpleNamespace(parsed=None if first else Candidate(analysis="x", status="cannot_answer"))
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message, finish_reason="length" if first else "stop")])

    class FakeOpenAI:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=Completions())

    fake = types.ModuleType("openai")
    fake.OpenAI = FakeOpenAI
    fake.LengthFinishReasonError = type("LengthFinishReasonError", (Exception,), {})
    monkeypatch.setitem(sys.modules, "openai", fake)
    _, _, call = provider.configure_model()
    with question_budget(5) as budget:
        out = call(GENERATE, "user")
        assert budget.used == 2  # the first request and the longer second one
    assert caps == [8192, 16384] and "cannot_answer" in out


def test_the_langchain_azure_model_retries_once_with_double_the_cap_when_cut_off(monkeypatch):
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langchain_openai import AzureChatOpenAI

    from sql_agent import agent as sql_agent

    seen = []

    def fake_generate(self, *args, **kwargs):
        seen.append(kwargs.get("max_completion_tokens"))  # the doubled cap goes out as the request's own max_completion_tokens
        reason = "length" if len(seen) == 1 else "stop"
        message = AIMessage(content="x", response_metadata={"finish_reason": reason})
        return ChatResult(generations=[ChatGeneration(message=message, generation_info={"finish_reason": reason})])

    monkeypatch.setattr(AzureChatOpenAI, "_generate", fake_generate)
    model = sql_agent._azure_chat_class()(
        azure_deployment="d", azure_endpoint="https://x.openai.azure.com", api_version="2024-12-01-preview",
        api_key="k", max_tokens=1000,
    )
    with question_budget(5) as budget:
        result = model._generate([])
        assert budget.used == 1  # the retry is counted (the first request is counted by the callback, not here)
    assert seen == [None, 2000] and result.generations[0].generation_info["finish_reason"] == "stop"


# --- the writer and the model objects ---------------------------------------------------------------------------

def test_the_sql_writer_stops_with_the_budget_message_and_does_not_retry():
    from unittest.mock import MagicMock

    from sql_agent.agent import ask_agent
    from sql_agent.tools.database import read_data, read_data_dictionary
    from sql_agent.workflow import build_sql_workflow

    agent = MagicMock()
    agent.invoke.side_effect = BudgetExceeded(24)
    result = ask_agent(build_sql_workflow(agent), "How many patients are there?",
                       dataset=read_data(), data_dictionary=read_data_dictionary())
    assert result.result.status == "error" and result.result.error == call_budget.BUDGET_MESSAGE
    assert agent.invoke.call_count == 1


def test_every_provider_builds_its_chat_model_with_the_budget_callback(monkeypatch):
    from sql_agent import agent as sql_agent

    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://x.openai.azure.com/")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "k")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "d")
    monkeypatch.setenv("API_KEY", "k")
    for provider in ("azure", "llama_cpp", "openai"):
        model = sql_agent._build_chat_model(provider)
        assert any(isinstance(cb, BudgetGuard) for cb in model.callbacks), provider


def test_a_part_of_a_split_question_can_share_the_questions_budget():
    with question_budget(3) as budget:
        spend()
        results = []
        worker = call_budget.bind(lambda: results.append(call_budget.current() is budget))
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
    assert results == [True]
