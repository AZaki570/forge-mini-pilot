"""SECUREQUERY_CROSS_CHECK: the local switch that turns the independent check off."""
from types import SimpleNamespace

import pandas as pd
import pytest

import api.main as main
from api.main import MountedDataset, QueryRequest
from sql_agent.result_builder import build_success_final_result
from verification.settings import CROSS_CHECK_ENV, cross_check_enabled


@pytest.mark.parametrize("value,expected", [
    (None, True), ("on", True), ("ON", True), ("1", True), ("", True),
    ("off", False), ("OFF", False), ("0", False), ("false", False), (" no ", False),
])
def test_switch_values(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv(CROSS_CHECK_ENV, raising=False)
    else:
        monkeypatch.setenv(CROSS_CHECK_ENV, value)
    assert cross_check_enabled() is expected


@pytest.fixture
def app(monkeypatch, tmp_path):
    frame = pd.DataFrame({"patient_id": ["P1", "P2"], "hr": [70, 80]})
    monkeypatch.setitem(main._datasets, "sw", MountedDataset(frame, pd.DataFrame(), {}))
    calls = {"sql": 0, "checker": 0}

    def fake_ask(workflow, question, **kw):
        calls["sql"] += 1
        result = build_success_final_result(
            question=question, sql="SELECT COUNT(*) AS n FROM patients", tables_used=["patients"],
            execution={"status": "success", "columns": ["n"], "rows": [{"n": 2}], "row_count": 1, "truncated": False},
            generation={"answer_title": "T"},
        )
        return SimpleNamespace(result=result)

    def fake_cross_check(question, *, frame, dictionary, run_sql_agent, checker, **_):
        calls["checker"] += 1
        return run_sql_agent(None)

    monkeypatch.setattr(main, "ask_agent", fake_ask)
    monkeypatch.setattr(main, "create_sql_workflow", lambda **_: object())
    monkeypatch.setattr(main, "get_active_model_provider", lambda: "azure")
    monkeypatch.setattr(main, "get_model_selection_status", lambda provider=None: {"configured": True, "missing": []})
    monkeypatch.setattr(main, "checker_llm", lambda provider: None)
    monkeypatch.setattr(main, "make_checker", lambda llm: None)
    monkeypatch.setattr(main, "cross_check", fake_cross_check)
    monkeypatch.setattr(main, "QUESTION_LOG", tmp_path / "log.jsonl")
    return calls


def ask():
    return main.query(QueryRequest(dataset_id="sw", question="how many rows?")).result


def test_on_runs_the_checker(monkeypatch, app):
    monkeypatch.delenv(CROSS_CHECK_ENV, raising=False)
    ask()
    assert app == {"sql": 1, "checker": 1}


def test_off_skips_the_checker_and_labels_the_answer(monkeypatch, app):
    monkeypatch.setenv(CROSS_CHECK_ENV, "off")
    result = ask()
    assert app == {"sql": 1, "checker": 0}
    assert result.status == "success" and result.data.rows == [{"n": 2}]
    cross = result.metadata.cross_check
    assert cross.status == "not_checked" and cross.category == "switched_off"
    assert result.metadata.answer_id is None  # an unchecked answer can't be rated or saved as an example
