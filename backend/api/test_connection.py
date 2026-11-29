"""Tests for the model connection test and model selection routes: no model call without settings, no upstream error
details leaked.
"""
from unittest.mock import MagicMock

from api.main import (
    ModelSelectionRequest,
    select_model,
    test_model_connection as connection_route,
)


def test_connection_test_skips_model_call_when_not_configured(monkeypatch):
    classify = MagicMock()
    monkeypatch.setattr(
        "api.main.get_active_model_provider",
        lambda: "azure",
    )
    monkeypatch.setattr(
        "api.main.get_model_selection_status",
        lambda provider: {
            "provider": provider,
            "label": "Azure OpenAI",
            "configured": False,
            "missing": ["AZURE_OPENAI_API_KEY"],
        },
    )
    monkeypatch.setattr("api.main.probe_structured_model", classify)

    result = connection_route()

    assert result["status"] == "not_configured"
    assert result["missing"] == ["AZURE_OPENAI_API_KEY"]
    classify.assert_not_called()


def test_connection_test_reports_success_after_structured_probe(monkeypatch):
    probe = MagicMock(ok=True)
    classify = MagicMock(return_value=probe)
    monkeypatch.setattr(
        "api.main.get_active_model_provider",
        lambda: "llama_cpp",
    )
    monkeypatch.setattr(
        "api.main.get_model_selection_status",
        lambda provider: {
            "provider": provider,
            "label": "Llama.cpp · Gemma 4 E2B",
            "configured": True,
            "missing": [],
        },
    )
    monkeypatch.setattr("api.main.probe_structured_model", classify)

    result = connection_route()

    assert result["status"] == "connected"
    assert result["provider"] == "llama_cpp"
    classify.assert_called_once()
    assert classify.call_args.kwargs["model_provider"] == "llama_cpp"


def test_connection_test_does_not_return_upstream_exception_details(monkeypatch):
    classify = MagicMock(side_effect=RuntimeError("private endpoint and secret"))
    monkeypatch.setattr(
        "api.main.get_active_model_provider",
        lambda: "azure",
    )
    monkeypatch.setattr(
        "api.main.get_model_selection_status",
        lambda provider: {
            "provider": provider,
            "label": "Azure OpenAI",
            "configured": True,
            "missing": [],
        },
    )
    monkeypatch.setattr("api.main.probe_structured_model", classify)

    result = connection_route()

    assert result["status"] == "failed"
    assert "private endpoint" not in result["message"]
    assert "secret" not in result["message"]


def test_model_selection_accepts_only_the_fixed_local_or_azure_provider(monkeypatch):
    monkeypatch.setattr(
        "api.main.set_active_model_provider",
        lambda provider: {
            "provider": provider,
            "label": "Llama.cpp · Gemma 4 E2B",
            "configured": True,
            "missing": [],
        },
    )

    result = select_model(ModelSelectionRequest(provider="llama_cpp"))

    assert result["provider"] == "llama_cpp"
