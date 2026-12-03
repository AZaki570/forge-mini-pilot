"""The Azure path against a mocked Azure OpenAI service (no network, no model).

A fake HTTP transport answers with the response shapes a real deployment gives: usage with cached and reasoning tokens,
a reply cut at the token cap, 400s that refuse a parameter or trip the content filter, 429 with Retry-After, 5xx,
timeouts, structured-output replies (function calling and strict json_schema) and empty replies. The REAL code paths are
driven through it: the LangChain Azure model (writer, form and chart calls) and the checker's direct client.
"""
import email.utils
import json
import logging
import threading
import time
from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import BaseModel

from core import azure_runtime as rt
from core import call_budget
from core import shared_context as sc
from sql_agent import agent as sql_agent
from sql_agent.callbacks import UsageLogger

MESSAGES = [("user", "hello")]
ENV_NAMES = (
    "SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS", "SECUREQUERY_MODEL_RETRY_SECONDS", "SECUREQUERY_MODEL_MAX_RETRIES",
    "SECUREQUERY_MODEL_TIMEOUT_SECONDS", "AZURE_REASONING_EFFORT", "AZURE_MAX_COMPLETION_TOKENS",
    "SECUREQUERY_MAX_MODEL_CALLS",
)


@pytest.fixture(autouse=True)
def azure_env(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://example.openai.azure.com/")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "nano")
    monkeypatch.setenv("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
    monkeypatch.setenv("SECUREQUERY_MODEL_RPS", "1000")  # the local rate limiter is not what is under test
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    rt.reset_state()
    sc.reset_reasoning_rejected()
    yield
    rt.reset_state()
    sc.reset_reasoning_rejected()


@pytest.fixture
def log():
    records: list[str] = []

    class Handler(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    logger = logging.getLogger("forge.sql_agent")
    handler, level = Handler(), logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield records
    logger.removeHandler(handler)
    logger.setLevel(level)


class FakeTime:
    """Time that only moves when something sleeps: retries and cool-downs run instantly."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    @property
    def slept(self):
        return sum(self.sleeps)


@pytest.fixture
def fake_time(monkeypatch):
    fake = FakeTime()
    monkeypatch.setattr(rt, "_clock", fake.clock)
    monkeypatch.setattr(rt, "_sleep", fake.sleep)
    return fake


# --- the mocked service ----------------------------------------------------------------------------------------------


def completion(content="ok", *, finish="stop", prompt=1200, out=300, cached=1024, reasoning=256, tool=None, refusal=None):
    """A chat completion shaped like Azure's, with the usage details gpt-5 style deployments report. `tool` is
    (name, arguments) for a function-calling reply."""
    message = {"role": "assistant", "content": content}
    if refusal is not None:
        message = {"role": "assistant", "content": None, "refusal": refusal}
    if tool is not None:
        name, arguments = tool
        message = {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}
    return httpx.Response(200, json={
        "id": "chatcmpl-1", "object": "chat.completion", "created": 0, "model": "gpt-5.4-nano",
        "choices": [{"index": 0, "finish_reason": finish, "message": message}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": out, "total_tokens": prompt + out,
                  "prompt_tokens_details": {"cached_tokens": cached},
                  "completion_tokens_details": {"reasoning_tokens": reasoning}},
    })


def error(status, *, code=None, message="error", param=None, headers=None):
    return httpx.Response(status, headers=headers or {}, json={
        "error": {"message": message, "type": "invalid_request_error", "param": param, "code": code}})


def content_filter_400():
    return error(400, code="content_filter", param="prompt", message=(
        "The response was filtered due to the prompt triggering Azure OpenAI's content management policy."))


class MockAzure:
    """Answers requests from a script: a response, an exception to raise (a timeout), or a function of the request body.
    The last step repeats when the script runs out."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests: list[dict] = []
        self.lock = threading.Lock()

    def handler(self, request: httpx.Request):
        body = json.loads(request.content) if request.content else {}
        with self.lock:
            self.requests.append(body)
            step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            step.request = request
            raise step
        return step(body) if callable(step) else step

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def azure_model(mock, monkeypatch, **updates):
    """The writer's real model factory, talking to the mock."""
    client = mock.client()
    monkeypatch.setattr(sql_agent, "_azure_transport_options", lambda: {"max_retries": 0, "timeout": 5, "http_client": client})
    model = sql_agent._build_chat_model("azure")
    return model.model_copy(update=updates) if updates else model


def checker_call(mock, monkeypatch):
    """The checker's real direct client (`configure_model`), talking to the mock through the real OpenAI SDK."""
    import openai
    from llm_checker import provider

    real = openai.OpenAI
    monkeypatch.setattr(openai, "OpenAI", lambda **kw: real(http_client=mock.client(), **kw))
    monkeypatch.setenv("CHECKER_PROVIDER", "azure")
    monkeypatch.setenv("CHECKER_AZURE_ENDPOINT", "https://example.openai.azure.com")
    monkeypatch.setenv("CHECKER_AZURE_API_KEY", "test-key")
    monkeypatch.setenv("CHECKER_AZURE_DEPLOYMENT", "nano")
    monkeypatch.setattr(provider, "load_dotenv", lambda *a, **k: None)
    return provider.configure_model()[2]


CANDIDATE = json.dumps({"analysis": "x", "status": "cannot_answer"})


# --- usage and cost --------------------------------------------------------------------------------------------------


def test_the_usage_line_has_cached_and_reasoning_tokens_and_the_question_gets_one_cost_line(monkeypatch, log):
    mock = MockAzure(completion("hello", prompt=1200, out=300, cached=1024, reasoning=256))
    model = azure_model(mock, monkeypatch)
    with call_budget.question_budget() as budget:
        reply = model.invoke(MESSAGES)
    assert reply.content == "hello"
    assert "TOKENS | in=1200 cached=1024 out=300 reasoning=256" in log
    assert log.count("COST | calls=1 in=1200 cached=1024 out=300 reasoning=256") == 1
    assert budget.used == 1 and mock.requests[0]["reasoning_effort"] == "low" and mock.requests[0]["max_completion_tokens"] == 8192


def test_a_split_question_logs_its_parts_and_a_total_that_includes_them(log):
    with call_budget.question_budget():
        call_budget.spend()
        call_budget.record_usage(10, 0, 5, 0)
        with call_budget.question_budget(share=False):
            call_budget.spend()
            call_budget.record_usage(7, 2, 3, 1)
    assert "COST | calls=1 in=7 cached=2 out=3 reasoning=1" in log
    assert "COST | calls=2 in=17 cached=2 out=8 reasoning=1" in log


def test_no_cost_line_for_a_question_that_called_no_model(log):
    with call_budget.question_budget():
        pass
    assert not [line for line in log if line.startswith("COST")]


def test_usage_falls_back_to_the_providers_totals_when_a_reply_has_no_per_message_usage(log):
    from langchain_core.outputs import Generation, LLMResult

    result = LLMResult(generations=[[Generation(text="x")]], llm_output={"token_usage": {
        "prompt_tokens": 10, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 4},
        "completion_tokens_details": {"reasoning_tokens": 2}}})
    UsageLogger().on_llm_end(result)
    assert "TOKENS | in=10 cached=4 out=5 reasoning=2" in log


def test_the_checkers_direct_client_logs_usage_too(monkeypatch, log):
    from llm_checker.agent import GENERATE

    call = checker_call(MockAzure(completion(CANDIDATE, prompt=900, out=120, cached=512, reasoning=64)), monkeypatch)
    with call_budget.question_budget():
        call(GENERATE, "{}")
    assert "TOKENS | in=900 cached=512 out=120 reasoning=64" in log
    assert "COST | calls=1 in=900 cached=512 out=120 reasoning=64" in log


# --- rate limits and busy services -----------------------------------------------------------------------------------


def test_a_429_waits_for_retry_after_and_is_not_counted_twice(monkeypatch, fake_time):
    mock = MockAzure(error(429, code="429", message="slow down", headers={"Retry-After": "2"}), completion("ok"))
    model = azure_model(mock, monkeypatch)
    with call_budget.question_budget() as budget:
        assert model.invoke(MESSAGES).content == "ok"
    assert len(mock.requests) == 2 and budget.used == 1  # two HTTP requests, one request against the budget
    assert 1.95 <= fake_time.slept <= 2.4


def test_retry_after_ms_wins_over_retry_after(monkeypatch, fake_time):
    mock = MockAzure(error(429, headers={"retry-after-ms": "1500", "Retry-After": "30"}), completion("ok"))
    azure_model(mock, monkeypatch).invoke(MESSAGES)
    assert 1.45 <= fake_time.slept <= 1.9


def test_a_429_that_never_clears_stops_after_three_retries_with_a_plain_message(monkeypatch, fake_time):
    mock = MockAzure(error(429, message="Rate limit reached"))
    model = azure_model(mock, monkeypatch)
    with pytest.raises(rt.ModelRateLimited) as caught:
        model.invoke(MESSAGES)
    assert len(mock.requests) == 4  # the first try and three retries: the SDK's own retries are off
    assert "rate limited" in caught.value.user_message and "RateLimitError" not in caught.value.user_message
    assert fake_time.slept <= 30
    assert model.max_retries == 0


def test_a_retry_after_longer_than_the_cap_is_not_waited_for(monkeypatch, fake_time):
    mock = MockAzure(error(429, headers={"Retry-After": "120"}))
    with pytest.raises(rt.ModelRateLimited):
        azure_model(mock, monkeypatch).invoke(MESSAGES)
    assert len(mock.requests) == 1 and fake_time.slept == 0


def test_a_retry_after_http_date_is_read():
    when = email.utils.formatdate(time.time() + 9, usegmt=True)
    response = httpx.Response(429, headers={"Retry-After": when}, request=httpx.Request("POST", "https://x"))
    error_ = type("RateLimitError", (Exception,), {})("x")
    error_.response, error_.status_code = response, 429
    assert 6 <= rt.retry_after_seconds(error_) <= 10


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_a_busy_or_failing_service_is_retried(monkeypatch, fake_time, status):
    mock = MockAzure(error(status, message="try later"), completion("ok"))
    assert azure_model(mock, monkeypatch).invoke(MESSAGES).content == "ok"
    assert len(mock.requests) == 2 and fake_time.slept > 0


def test_a_persistent_503_ends_as_a_temporary_error(monkeypatch, fake_time):
    mock = MockAzure(error(503))
    with pytest.raises(rt.ModelUnavailable) as caught:
        azure_model(mock, monkeypatch).invoke(MESSAGES)
    assert len(mock.requests) == 4 and "temporary error" in caught.value.user_message


def test_a_timeout_is_retried_once_then_reported(monkeypatch, fake_time):
    mock = MockAzure(httpx.ReadTimeout("slow"))
    with pytest.raises(rt.ModelTimedOut) as caught:
        azure_model(mock, monkeypatch).invoke(MESSAGES)
    assert len(mock.requests) == 2 and "too long" in caught.value.user_message


def test_a_timeout_that_clears_on_the_retry_answers(monkeypatch, fake_time):
    mock = MockAzure(httpx.ReadTimeout("slow"), completion("ok"))
    assert azure_model(mock, monkeypatch).invoke(MESSAGES).content == "ok"


def test_a_dropped_connection_is_retried(monkeypatch, fake_time):
    mock = MockAzure(httpx.ConnectError("refused"), completion("ok"))
    assert azure_model(mock, monkeypatch).invoke(MESSAGES).content == "ok"
    assert len(mock.requests) == 2


def test_retries_can_be_switched_off(monkeypatch, fake_time):
    monkeypatch.setenv("SECUREQUERY_MODEL_MAX_RETRIES", "0")
    mock = MockAzure(error(429, headers={"Retry-After": "1"}), completion("ok"))
    with pytest.raises(rt.ModelRateLimited):
        azure_model(mock, monkeypatch).invoke(MESSAGES)
    assert len(mock.requests) == 1


@pytest.mark.parametrize("status,code", [(401, "401"), (404, "DeploymentNotFound"), (400, "invalid_request")])
def test_a_permanent_error_is_not_retried_and_stays_what_it_was(monkeypatch, fake_time, status, code):
    mock = MockAzure(error(status, code=code, message="no"))
    with pytest.raises(Exception) as caught:
        azure_model(mock, monkeypatch).invoke(MESSAGES)
    assert len(mock.requests) == 1 and not isinstance(caught.value, rt.ModelServiceError)
    assert rt.user_message(caught.value) is None


def test_an_exhausted_quota_is_not_retried(monkeypatch, fake_time):
    mock = MockAzure(error(429, code="insufficient_quota", message="You exceeded your current quota"))
    with pytest.raises(rt.ModelQuotaUsedUp):
        azure_model(mock, monkeypatch).invoke(MESSAGES)
    assert len(mock.requests) == 1


# --- parameters a deployment refuses ---------------------------------------------------------------------------------


def test_a_refused_reasoning_effort_is_left_out_and_remembered(monkeypatch):
    mock = MockAzure(error(400, code="unsupported_parameter", param="reasoning_effort",
                           message="Unsupported parameter: 'reasoning_effort' is not supported with this model."),
                     completion("ok"))
    model = azure_model(mock, monkeypatch)
    assert model.invoke(MESSAGES).content == "ok"
    assert "reasoning_effort" in mock.requests[0] and "reasoning_effort" not in mock.requests[1]
    model.invoke(MESSAGES)
    assert "reasoning_effort" not in mock.requests[2]
    assert sc.reasoning_was_rejected()


def test_a_refused_max_completion_tokens_is_left_out_and_does_not_blame_reasoning(monkeypatch):
    mock = MockAzure(error(400, code="unsupported_parameter", param="max_completion_tokens",
                           message="Unsupported parameter: 'max_completion_tokens' is not supported with this model."),
                     completion("ok"))
    model = azure_model(mock, monkeypatch)
    assert model.invoke(MESSAGES).content == "ok"
    assert "max_completion_tokens" in mock.requests[0] and "max_completion_tokens" not in mock.requests[1]
    assert mock.requests[1].get("reasoning_effort") == "low"  # only the refused parameter is dropped
    assert not sc.reasoning_was_rejected()
    model.invoke(MESSAGES)
    assert "max_completion_tokens" not in mock.requests[2]


def test_a_refused_temperature_is_left_out(monkeypatch):
    mock = MockAzure(error(400, code="unsupported_value", param="temperature", message=(
        "Unsupported value: 'temperature' does not support 0.3 with this model. Only the default (1) value is supported.")),
                     completion("ok"))
    model = azure_model(mock, monkeypatch, temperature=0.3)
    assert model.invoke(MESSAGES).content == "ok"
    assert "temperature" in mock.requests[0] and "temperature" not in mock.requests[1]


# --- content filter, refusals, empty and cut-off replies -------------------------------------------------------------


def test_a_prompt_the_content_filter_blocks_ends_as_a_typed_error_and_is_not_retried(monkeypatch, fake_time):
    mock = MockAzure(content_filter_400())
    with pytest.raises(rt.ContentFiltered) as caught:
        azure_model(mock, monkeypatch).invoke(MESSAGES)
    assert len(mock.requests) == 1 and "content filter" in caught.value.user_message


def test_a_reply_the_content_filter_cut_short_is_not_parsed(monkeypatch):
    mock = MockAzure(completion("partial", finish="content_filter"))
    with pytest.raises(rt.ContentFiltered):
        azure_model(mock, monkeypatch).invoke(MESSAGES)
    assert len(mock.requests) == 1


def test_a_reply_cut_at_the_cap_by_reasoning_is_asked_for_again_with_twice_the_room(monkeypatch):
    first = completion("", finish="length", prompt=900, out=8192, cached=0, reasoning=8192)
    mock = MockAzure(first, completion("answer", out=500, reasoning=300))
    with call_budget.question_budget() as budget:
        reply = azure_model(mock, monkeypatch).invoke(MESSAGES)
    assert reply.content == "answer"
    assert [r["max_completion_tokens"] for r in mock.requests] == [8192, 16384]
    assert budget.used == 2  # the second request is a model call like any other


# --- structured output -----------------------------------------------------------------------------------------------


class Answer(BaseModel):
    sql: str
    unit: str


def test_a_function_calling_structured_reply_is_read(monkeypatch):
    def reply(body):
        name = body["tools"][0]["function"]["name"]
        return completion(tool=(name, {"sql": "SELECT 1", "unit": "patients"}))

    mock = MockAzure(reply)
    out = azure_model(mock, monkeypatch).with_structured_output(Answer, method="function_calling").invoke(MESSAGES)
    assert out == Answer(sql="SELECT 1", unit="patients")
    assert mock.requests[0]["tools"][0]["function"]["name"] == "Answer"


def test_the_default_structured_output_method_works_against_the_mock(monkeypatch):
    """Whichever shape LangChain picks by default (function calling or a json_schema response format) is read."""
    def reply(body):
        if "tools" in body:
            return completion(tool=(body["tools"][0]["function"]["name"], {"sql": "SELECT 1", "unit": "patients"}))
        return completion(json.dumps({"sql": "SELECT 1", "unit": "patients"}))

    out = azure_model(MockAzure(reply), monkeypatch).with_structured_output(Answer).invoke(MESSAGES)
    assert out == Answer(sql="SELECT 1", unit="patients")


def test_a_strict_json_schema_structured_reply_is_read(monkeypatch):
    mock = MockAzure(completion(json.dumps({"sql": "SELECT 1", "unit": "patients"})))
    out = azure_model(mock, monkeypatch).with_structured_output(Answer, method="json_schema", strict=True).invoke(MESSAGES)
    assert out == Answer(sql="SELECT 1", unit="patients")
    assert mock.requests[0]["response_format"]["type"] == "json_schema"


def test_the_checkers_structured_call_reads_a_strict_json_schema_reply(monkeypatch):
    from llm_checker.agent import GENERATE

    mock = MockAzure(completion(CANDIDATE))
    reply = json.loads(checker_call(mock, monkeypatch)(GENERATE, "{}"))
    assert reply["status"] == "cannot_answer"
    assert mock.requests[0]["response_format"]["type"] == "json_schema" and mock.requests[0]["reasoning_effort"] == "low"


def test_the_checkers_structured_call_drops_a_refused_cap_and_remembers_it(monkeypatch):
    from llm_checker.agent import GENERATE

    refuse = error(400, code="unsupported_parameter", param="max_completion_tokens",
                   message="Unsupported parameter: 'max_completion_tokens' is not supported with this model.")
    mock = MockAzure(refuse, completion(CANDIDATE))
    call = checker_call(mock, monkeypatch)
    call(GENERATE, "{}")
    assert "max_completion_tokens" in mock.requests[0] and "max_completion_tokens" not in mock.requests[1]
    call(GENERATE, "{}")
    assert "max_completion_tokens" not in mock.requests[2]


def test_the_checkers_call_retries_a_429_with_the_real_sdk_headers(monkeypatch, fake_time):
    from llm_checker.agent import GENERATE

    mock = MockAzure(error(429, headers={"retry-after-ms": "2500"}), completion(CANDIDATE))
    with call_budget.question_budget() as budget:
        checker_call(mock, monkeypatch)(GENERATE, "{}")
    assert len(mock.requests) == 2 and budget.used == 1
    assert 2.45 <= fake_time.slept <= 2.9


def test_an_empty_structured_reply_is_asked_for_once_more_then_reported(monkeypatch, fake_time):
    from llm_checker.agent import GENERATE

    mock = MockAzure(completion(""))
    with pytest.raises(rt.ModelEmptyReply):
        checker_call(mock, monkeypatch)(GENERATE, "{}")
    assert len(mock.requests) == 2 and fake_time.slept == 0  # no waiting for an empty reply


def test_an_empty_reply_that_the_retry_fixes_is_used(monkeypatch, fake_time):
    from llm_checker.agent import GENERATE

    mock = MockAzure(completion(""), completion(CANDIDATE))
    assert json.loads(checker_call(mock, monkeypatch)(GENERATE, "{}"))["status"] == "cannot_answer"


def test_a_plain_text_reading_may_be_empty_without_an_error(monkeypatch):
    from question.understanding import UNDERSTAND_SYSTEM

    mock = MockAzure(completion(""))
    assert checker_call(mock, monkeypatch)(UNDERSTAND_SYSTEM, "question") == ""


def test_a_model_that_declines_is_reported_as_a_refusal(monkeypatch):
    from llm_checker.agent import GENERATE

    mock = MockAzure(completion(refusal="I can't help with that."))
    with pytest.raises(rt.ModelRefused):
        checker_call(mock, monkeypatch)(GENERATE, "{}")
    assert len(mock.requests) == 1


# --- what the person sees --------------------------------------------------------------------------------------------


def test_a_content_filter_refusal_on_the_checker_ends_as_could_not_verify(monkeypatch):
    from llm_checker.agent import check_question

    call = checker_call(MockAzure(content_filter_400()), monkeypatch)
    result = check_question("How many patients are there?", call, max_attempts=3)
    assert result.status == "cannot_verify" and result.reason == rt.ContentFiltered.user_message


def test_a_content_filter_refusal_on_the_checker_side_of_the_cross_check_is_a_failed_round_not_a_crash(monkeypatch):
    from sql_agent.tools.database import read_data, read_data_dictionary
    from verification.llm_checker_side import LlmSqlChecker, checker_attempt

    call = checker_call(MockAzure(content_filter_400()), monkeypatch)
    attempt = checker_attempt(LlmSqlChecker(model=call), "How many patients are there?", read_data(), read_data_dictionary(), None)
    assert attempt.run.ok is False and "content filter" in attempt.run.error


@pytest.mark.parametrize("error_class", [rt.ModelRateLimited, rt.ContentFiltered, rt.ModelTimedOut, rt.ModelUnavailable])
def test_the_writer_shows_the_reason_when_the_ai_service_fails(error_class):
    from sql_agent.agent import ask_agent
    from sql_agent.tools.database import read_data, read_data_dictionary
    from sql_agent.workflow import build_sql_workflow

    agent = MagicMock()
    agent.invoke.side_effect = error_class()
    out = ask_agent(build_sql_workflow(agent), "How many patients are there?", dataset=read_data(), data_dictionary=read_data_dictionary())
    assert out.result.error == error_class.user_message and "Model generation failed" not in out.result.error


def test_messages_name_no_class_and_no_data():
    for cls in (rt.ModelRateLimited, rt.ModelUnavailable, rt.ModelTimedOut, rt.ModelUnreachable, rt.ContentFiltered,
                rt.ModelRefused, rt.ModelEmptyReply, rt.ModelQuotaUsedUp):
        assert cls.user_message.endswith(".") and "Error" not in cls.user_message


# --- the concurrency cap and the shared cool-down --------------------------------------------------------------------


def _in_flight_peak(monkeypatch, limit, threads=6):
    monkeypatch.setenv("SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS", str(limit))
    state = {"now": 0, "peak": 0}
    lock = threading.Lock()

    def slow(body):
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        time.sleep(0.15)
        with lock:
            state["now"] -= 1
        return completion("ok")

    model = azure_model(MockAzure(slow), monkeypatch)
    workers = [threading.Thread(target=lambda: model.invoke(MESSAGES)) for _ in range(threads)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=20)
    assert not any(worker.is_alive() for worker in workers)
    return state["peak"]


def test_no_more_requests_than_the_cap_are_in_flight_at_once(monkeypatch):
    assert _in_flight_peak(monkeypatch, 2) == 2


def test_the_cap_can_be_switched_off(monkeypatch):
    assert _in_flight_peak(monkeypatch, 0) >= 3


def test_a_429_makes_every_other_caller_wait_too(fake_time):
    rt.note_rate_limited(3.0)
    token = rt.acquire_slot("another caller")
    rt.release_slot(token)
    assert 2.99 <= fake_time.slept <= 3.3


def test_the_shared_cool_down_is_capped(fake_time):
    rt.note_rate_limited(600.0)
    rt.release_slot(rt.acquire_slot("another caller"))
    assert fake_time.slept <= 30.3


def test_a_place_is_given_back_when_the_request_fails(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS", "1")
    model = azure_model(MockAzure(error(400, code="invalid_request", message="no"), completion("ok")), monkeypatch)
    with pytest.raises(Exception):
        model.invoke(MESSAGES)
    assert model.invoke(MESSAGES).content == "ok"  # a leaked place would hang here


# --- cancellation ----------------------------------------------------------------------------------------------------


def test_a_sleeping_retry_wakes_up_and_stops_when_the_question_is_cancelled(monkeypatch, fake_time):
    mock = MockAzure(error(429, headers={"Retry-After": "20"}), completion("ok"))
    model = azure_model(mock, monkeypatch)
    with call_budget.question_budget() as budget:
        def cancel_during_the_first_sleep(seconds):
            fake_time.sleep(seconds)
            budget.cancel()

        monkeypatch.setattr(rt, "_sleep", cancel_during_the_first_sleep)
        with pytest.raises(call_budget.BudgetExceeded):
            model.invoke(MESSAGES)
    assert len(mock.requests) == 1 and fake_time.slept < 1


def test_a_caller_waiting_for_a_place_stops_when_the_question_is_cancelled(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS", "1")
    holder = rt.acquire_slot("the holder")
    outcome: list = []
    with call_budget.question_budget() as budget:
        def waiter():
            try:
                rt.acquire_slot("the waiter")
                outcome.append("got a place")
            except call_budget.BudgetExceeded:
                outcome.append("cancelled")

        thread = threading.Thread(target=call_budget.bind(waiter))
        thread.start()
        time.sleep(0.3)
        budget.cancel()
        thread.join(timeout=5)
    rt.release_slot(holder)
    assert outcome == ["cancelled"] and not thread.is_alive()


# --- classification and settings -------------------------------------------------------------------------------------


def test_the_settings_have_the_documented_defaults_and_can_be_switched_off(monkeypatch):
    assert rt.max_concurrent_calls() == 4 and rt.max_retries() == 3 and rt.retry_seconds() == 30 and rt.request_timeout() == 180
    monkeypatch.setenv("SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS", "0")
    assert rt.max_concurrent_calls() is None
    monkeypatch.setenv("SECUREQUERY_MODEL_RETRY_SECONDS", "off")
    assert rt.retry_seconds() == 0
    monkeypatch.setenv("SECUREQUERY_MODEL_MAX_RETRIES", "bogus")
    assert rt.max_retries() == 3


def test_a_400_that_names_another_parameter_is_not_a_reasoning_rejection():
    class Refused(Exception):
        status_code = 400

    other = Refused("Unsupported parameter: 'max_completion_tokens' is not supported with this model.")
    assert sc.is_reasoning_rejection(other) is False
    assert rt.rejected_parameter(other) == "max_completion_tokens"
    assert sc.is_reasoning_rejection(Refused("Unsupported parameter: 'reasoning_effort' is not supported.")) is True
