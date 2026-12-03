"""The forge engine switch (SECUREQUERY_ENGINE=forge): agreement becomes a checked metric, disagreement explains each side without values, and the API uses the engine when selected."""

import re
from pathlib import Path

import pandas as pd
import pytest

import api.main as main
from api.main import MountedDataset, QueryRequest
from forge.contracts import AgentReply
from verification import forge_engine
from verification.forge_engine import ENGINE_ENV, forge_enabled, run_forge_pipeline

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
QUESTION = "How many patients were on mechanical ventilation at any point during their ICU stay?"
GOLD = AgentReply(code="answer = df.loc[df.mechanical_ventilation == 1, 'patient_id'].nunique()", unit="patients")
WRONG = AgentReply(code="answer = int((df.mechanical_ventilation == 1).sum())", unit="patients")
BROKEN = AgentReply(code="answer = df.not_a_column.sum()", unit="patients")


@pytest.fixture(scope="module")
def frame():
    return pd.read_csv(DATA_DIR / "icu_synthetic_patient_days.csv")


@pytest.fixture(scope="module")
def dictionary():
    return pd.read_csv(DATA_DIR / "data_dictionary.csv")


def use_agents(monkeypatch, writer_reply, checker_reply):
    monkeypatch.setattr(forge_engine, "checker_llm", lambda provider: None)
    monkeypatch.setattr(forge_engine, "make_writer", lambda llm: lambda q, b, f: writer_reply)
    monkeypatch.setattr(forge_engine, "make_checker", lambda llm: lambda q, b, f: checker_reply)


def run(frame, dictionary):
    return run_forge_pipeline(QUESTION, frame, dictionary, "azure")


def test_switch_values(monkeypatch):
    monkeypatch.delenv(ENGINE_ENV, raising=False)
    assert forge_enabled() is False
    monkeypatch.setenv(ENGINE_ENV, "FORGE")
    assert forge_enabled() is True
    monkeypatch.setenv(ENGINE_ENV, "sql_agent")
    assert forge_enabled() is False


def test_agreement_becomes_a_checked_metric(monkeypatch, frame, dictionary):
    use_agents(monkeypatch, GOLD, GOLD)
    result = run(frame, dictionary)
    assert result.status == "success"
    assert result.answer.type == "metric" and result.answer.value == 40
    assert result.metadata.cross_check.status == "agreed"
    assert result.metadata.sql.startswith("-- Written in pandas")
    assert result.metadata.answer_id is None  # pandas answers are not saved as SQL examples


def test_disagreement_explains_each_side_without_values(monkeypatch, frame, dictionary):
    use_agents(monkeypatch, GOLD, WRONG)
    result = run(frame, dictionary)
    assert result.status == "error" and result.error == forge_engine.CANNOT_VERIFY
    cross = result.metadata.cross_check
    assert cross.status == "disagreed" and cross.category == "values"
    assert [m.kind for m in cross.methods] == ["pandas_writer", "pandas_check"]
    assert cross.methods[0].code and cross.methods[1].code
    assert "forge pipeline" in cross.note and "no SQL agent" in cross.note
    text = " ".join([cross.reason, cross.explanation, cross.note, *cross.suggestions, *(a.summary for a in cross.attempts)])
    assert not re.search(r"\b40\b", text)
    assert not re.search(rf"\b{int((frame.mechanical_ventilation == 1).sum())}\b", text)


def test_a_failing_side_is_named(monkeypatch, frame, dictionary):
    use_agents(monkeypatch, GOLD, BROKEN)
    cross = run(frame, dictionary).metadata.cross_check
    assert cross.category == "failed_run"
    assert [m.outcome for m in cross.methods] == ["answered", "failed"]


def test_agent_crash_becomes_an_error_result(monkeypatch, frame, dictionary):
    monkeypatch.setattr(forge_engine, "checker_llm", lambda provider: (_ for _ in ()).throw(RuntimeError("boom")))
    result = run(frame, dictionary)
    assert result.status == "error" and "RuntimeError" in result.error


def test_the_api_uses_the_forge_engine_when_selected(monkeypatch, frame, dictionary, tmp_path):
    monkeypatch.setenv(ENGINE_ENV, "forge")
    monkeypatch.setitem(main._datasets, "fe", MountedDataset(frame, dictionary, {}))
    monkeypatch.setattr(main, "get_active_model_provider", lambda: "azure")
    monkeypatch.setattr(main, "get_model_selection_status", lambda provider=None: {"configured": True, "missing": []})
    sentinel = main.build_error_final_result(question=QUESTION, error="from forge")
    monkeypatch.setattr(main, "run_forge_pipeline", lambda q, f, d, p: sentinel)
    monkeypatch.setattr(main, "create_sql_workflow", lambda **_: (_ for _ in ()).throw(AssertionError("SQL agent must not run")))
    result = main.query(QueryRequest(dataset_id="fe", question=QUESTION)).result
    assert result.error == "from forge"
