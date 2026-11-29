"""Tests for the SQL agent entry points: factories, system prompt, Azure/local model setup and ask_agent."""
from unittest.mock import MagicMock

from sql_agent import agent as agent_module
from sql_agent.agent import (
    ask_agent,
    build_system_prompt,
    create_sql_agent,
    create_sql_generator,
    create_sql_workflow,
    get_azure_connection_status,
    get_active_model_provider,
    get_model_selection_status,
    set_active_model_provider,
)
from sql_agent.result_builder import build_success_final_result
from sql_agent.state import SQLAgentOutput

VALID_SQL = (
    "SELECT sex, AVG(age_years) AS avg_age FROM "
    "(SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex"
)


def test_create_sql_agent_aliases_workflow_factory():
    assert create_sql_agent is create_sql_workflow


def test_create_sql_generator_has_no_tools(monkeypatch):
    captured: dict = {}

    def fake_create_agent(*_args, **kwargs):
        captured["tools"] = kwargs["tools"]
        return MagicMock()

    monkeypatch.setattr("sql_agent.agent.create_agent", fake_create_agent)
    monkeypatch.setattr("sql_agent.agent.ChatOpenAI", MagicMock())

    create_sql_generator(model=MagicMock())

    assert captured["tools"] == []


def test_build_system_prompt_mentions_prefetched_context():
    prompt = build_system_prompt()

    assert "prefetched_context" in prompt
    assert "SQL Agent" in prompt


def test_azure_connection_status_accepts_standard_azure_environment(monkeypatch):
    monkeypatch.setenv("PROVIDER", "azure")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://sample.openai.azure.com/")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-secret")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-deployment")
    monkeypatch.setenv("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")

    status = get_azure_connection_status()

    assert status == {"provider": "azure", "configured": True, "missing": []}
    assert "test-secret" not in str(status)


def test_azure_connection_status_reports_missing_settings_without_values(monkeypatch):
    monkeypatch.setenv("PROVIDER", "azure")
    for name in (
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_ENDPOINT",
        "AZURE_OPENAI_API_KEY",
        "API_KEY",
        "AZURE_OPENAI_DEPLOYMENT",
        "MODEL",
    ):
        monkeypatch.delenv(name, raising=False)

    status = get_azure_connection_status()

    assert status["configured"] is False
    assert status["missing"] == [
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_API_KEY",
        "AZURE_OPENAI_DEPLOYMENT",
    ]


def test_llama_cpp_model_uses_local_openai_compatible_endpoint(monkeypatch):
    captured = {}

    class FakeChatModel:
        def __init__(self, **options):
            captured.update(options)

    monkeypatch.setattr(agent_module, "ChatOpenAI", FakeChatModel)
    monkeypatch.setenv("LLAMA_CPP_BASE_URL", "http://127.0.0.1:9931")
    monkeypatch.setenv("LLAMA_CPP_MODEL", "gemma-e2b-local")
    monkeypatch.setenv("LLAMA_CPP_API_KEY", "local-test-key")
    agent_module._create_chat_model.cache_clear()

    model = agent_module.create_chat_model("llama_cpp")

    assert isinstance(model, FakeChatModel)
    assert captured["model"] == "gemma-e2b-local"
    assert captured["base_url"] == "http://127.0.0.1:9931/v1"
    assert captured["api_key"] == "local-test-key"
    assert "rate_limiter" not in captured
    agent_module._create_chat_model.cache_clear()


def test_model_switch_is_limited_to_the_two_ui_providers(monkeypatch):
    monkeypatch.setattr(agent_module, "_active_model_provider", "azure")
    monkeypatch.setenv("LLAMA_CPP_BASE_URL", "http://127.0.0.1:9931/v1")

    selection = set_active_model_provider("llama_cpp")

    assert selection["provider"] == "llama_cpp"
    assert selection["label"] == "Llama.cpp · Gemma 4 E2B"
    assert get_active_model_provider() == "llama_cpp"
    assert get_model_selection_status("llama_cpp")["configured"] is True

    try:
        set_active_model_provider("http://untrusted.example")
    except ValueError as exc:
        assert "azure or llama_cpp" in str(exc)
    else:
        raise AssertionError("unexpected provider was accepted")


def test_ask_agent_maps_workflow_state_to_output():
    final = build_success_final_result(
        question="avg age by sex",
        sql=VALID_SQL,
        tables_used=["patients"],
        execution={
            "status": "success",
            "columns": ["sex", "avg_age"],
            "rows": [{"sex": "M", "avg_age": 65.0}],
            "row_count": 1,
            "truncated": False,
        },
        generation={"explanation": "Average age by sex at patient level."},
    )
    workflow = MagicMock()
    workflow.invoke.return_value = {"final_response": final}

    output = ask_agent(workflow, "avg age by sex")

    assert isinstance(output, SQLAgentOutput)
    assert output.result == final
    assert output.result.metadata is not None
    assert output.result.metadata.verified is True
    workflow.invoke.assert_called_once()


def test_ask_agent_handles_missing_final_response():
    workflow = MagicMock()
    workflow.invoke.return_value = {}

    output = ask_agent(workflow, "missing final")

    assert output.result.status == "error"
    assert "without a final response" in (output.result.error or "")
