"""Tests for the Azure reasoning-effort and token-cap settings, including the one-time retry when the model rejects them.
"""
import pytest

from core import shared_context as sc
from sql_agent import agent as sql_agent


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    sc.reset_reasoning_rejected()
    monkeypatch.delenv("AZURE_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("AZURE_MAX_COMPLETION_TOKENS", raising=False)
    yield
    sc.reset_reasoning_rejected()


class Rejected(Exception):
    status_code = 400

    def __init__(self):
        super().__init__("Unsupported parameter: 'reasoning_effort' is not supported with this model.")


def test_default_effort_is_low_and_is_passed():
    seen = []
    assert sc.call_with_reasoning_retry(lambda effort: seen.append(effort) or "ok") == "ok"
    assert seen == ["low"]
    assert sql_agent._azure_reasoning_options() == {"reasoning_effort": "low", "max_tokens": 8192}


def test_setting_values_and_off(monkeypatch):
    monkeypatch.setenv("AZURE_REASONING_EFFORT", "High")
    assert sc.azure_reasoning_effort() == "high"
    monkeypatch.setenv("AZURE_REASONING_EFFORT", "off")
    seen = []
    sc.call_with_reasoning_retry(lambda effort: seen.append(effort))
    assert seen == [None]
    assert sql_agent._azure_reasoning_options() == {"max_tokens": 8192}
    monkeypatch.setenv("AZURE_REASONING_EFFORT", "bogus")
    assert sc.azure_reasoning_effort() == "low"


def test_a_400_retries_once_without_effort_and_is_remembered():
    seen = []

    def call(effort):
        seen.append(effort)
        if effort:
            raise Rejected()
        return "ok"

    assert sc.call_with_reasoning_retry(call) == "ok"
    assert seen == ["low", None]
    seen.clear()
    assert sc.call_with_reasoning_retry(call) == "ok"
    assert seen == [None]  # later calls skip it


def test_other_errors_are_not_retried():
    class Other(Exception):
        status_code = 400

    def call(effort):
        raise Other("content filter")

    with pytest.raises(Other):
        sc.call_with_reasoning_retry(call)
    assert not sc.reasoning_was_rejected()


def test_max_completion_tokens_defaults_to_8192_and_can_be_changed_or_switched_off(monkeypatch):
    assert sc.azure_max_completion_tokens() == 8192
    assert sql_agent._azure_reasoning_options()["max_tokens"] == 8192
    monkeypatch.setenv("AZURE_MAX_COMPLETION_TOKENS", "5000")
    assert sql_agent._azure_reasoning_options()["max_tokens"] == 5000
    monkeypatch.setenv("AZURE_MAX_COMPLETION_TOKENS", "off")
    assert "max_tokens" not in sql_agent._azure_reasoning_options()


def test_cache_key_changes_with_the_settings(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://x.openai.azure.com/")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "k")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "d")
    base = sql_agent._model_config_key("azure")
    monkeypatch.setenv("AZURE_REASONING_EFFORT", "high")
    assert sql_agent._model_config_key("azure") != base
    monkeypatch.setenv("AZURE_MAX_COMPLETION_TOKENS", "5000")
    assert sql_agent._model_config_key("azure")[-1] == 5000


def test_checker_provider_passes_effort_and_retries(monkeypatch):
    import sys, types
    from llm_checker import provider
    from llm_checker.agent import Candidate, GENERATE

    calls = []

    class Completions:
        def parse(self, **kwargs):
            calls.append(kwargs)
            if "reasoning_effort" in kwargs:
                raise Rejected()
            message = types.SimpleNamespace(parsed=Candidate(analysis="x", status="cannot_answer"))
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])

    class FakeOpenAI:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=Completions())

    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=FakeOpenAI))
    monkeypatch.setenv("CHECKER_PROVIDER", "azure")
    monkeypatch.setenv("CHECKER_AZURE_ENDPOINT", "https://x.openai.azure.com")
    monkeypatch.setenv("CHECKER_AZURE_API_KEY", "k")
    monkeypatch.setenv("CHECKER_AZURE_DEPLOYMENT", "d")
    monkeypatch.setattr(provider, "load_dotenv", lambda *a, **k: None)
    _, _, call = provider.configure_model()
    call(GENERATE, "{}")
    assert calls[0]["reasoning_effort"] == "low" and "reasoning_effort" not in calls[1]
    calls.clear()
    call(GENERATE, "{}")
    assert len(calls) == 1 and "reasoning_effort" not in calls[0]


def test_structured_calls_on_the_local_model_have_a_reply_ceiling(monkeypatch):
    """A runaway reply on a 20k-token global cap is two minutes of waiting; structured replies need about 1k tokens."""
    from sql_agent.agent import capped_model, create_chat_model

    monkeypatch.setenv("LLAMA_CPP_MAX_TOKENS", "20480")
    create_chat_model.__wrapped__ if hasattr(create_chat_model, "__wrapped__") else None
    model = capped_model("llama_cpp")
    assert model.max_tokens == 4096
    monkeypatch.setenv("SECUREQUERY_STRUCTURED_MAX_TOKENS", "2048")
    assert capped_model("llama_cpp").max_tokens == 2048
    monkeypatch.setenv("LLAMA_CPP_MAX_TOKENS", "1024")  # a lower global cap still wins
    assert capped_model("llama_cpp").max_tokens == 1024
