"""Tests for the query route with the cross-check on: agreed answers, disagreement, feedback to the writer, and the data-
team report.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import api.main as main
from api.main import DataTeamReport, MountedDataset, QueryRequest
from forge.prep import parse_dictionary
from sql_agent.state import SQLAgentOutput
from verification.cross_check import CANNOT_VERIFY
from verification.test.test_sql_side import VENT_SQL, make_final

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
QUESTION = "How many patients were on mechanical ventilation at any point during their ICU stay?"
GOLD = "answer = df.loc[df.mechanical_ventilation == 1, 'patient_id'].nunique()"
DOUBLE_COUNT = "answer = int((df.mechanical_ventilation == 1).sum())"


def fake_llm(code):
    reply = json.dumps({"code": code, "unit": "patients"})
    return lambda system, user: f"```json\n{reply}\n```"


@pytest.fixture
def mounted(monkeypatch):
    frame = pd.read_csv(DATA_DIR / "icu_synthetic_patient_days.csv")
    dictionary = pd.read_csv(DATA_DIR / "data_dictionary.csv")
    monkeypatch.setitem(main._datasets, "synthetic",
                        MountedDataset(frame=frame, dictionary=dictionary, columns=parse_dictionary(dictionary)))
    monkeypatch.setattr(main, "get_active_model_provider", lambda: "azure")
    monkeypatch.setattr(main, "get_model_selection_status",
                        lambda provider=None: {"provider": "azure", "configured": True, "missing": []})
    monkeypatch.setattr(main, "create_sql_workflow", lambda model_provider=None: None)
    monkeypatch.setattr(main, "ask_agent",
                        lambda workflow, question, **kwargs: SQLAgentOutput(result=make_final(["n"], [{"n": 40}], sql=VENT_SQL)))


def test_query_returns_cross_checked_result(mounted, monkeypatch):
    monkeypatch.setattr(main, "checker_llm", lambda provider: fake_llm(GOLD))
    result = main.query(QueryRequest(dataset_id="synthetic", question=QUESTION)).result
    assert result.status == "success"
    assert result.data.rows == [{"n": 40}]
    assert result.metadata.cross_check.status == "agreed"


def test_query_disagreement_returns_cannot_verify(mounted, monkeypatch):
    monkeypatch.setenv("SECUREQUERY_DEBUG", "on")
    monkeypatch.setattr(main, "checker_llm", lambda provider: fake_llm(DOUBLE_COUNT))
    result = main.query(QueryRequest(dataset_id="synthetic", question=QUESTION)).result
    assert result.error == CANNOT_VERIFY
    assert result.data is None
    assert result.metadata.cross_check.status == "disagreed"


def test_feedback_reaches_the_sql_agent(mounted, monkeypatch):
    seen = []

    def recording_ask_agent(workflow, question, **kwargs):
        seen.append(kwargs.get("feedback"))
        # A different query each call, as a real agent changes its answer after feedback (an unchanged one stops early).
        return SQLAgentOutput(result=make_final(["n"], [{"n": 40}], sql=f"{VENT_SQL} /* {len(seen)} */"))

    monkeypatch.setattr(main, "ask_agent", recording_ask_agent)
    monkeypatch.setattr(main, "checker_llm", lambda provider: fake_llm(DOUBLE_COUNT))
    main.query(QueryRequest(dataset_id="synthetic", question=QUESTION))
    assert seen[0] is None
    assert len(seen) == 3 and all(seen[1:])  # three rounds by default (SECUREQUERY_CROSS_CHECK_ROUNDS)


def test_data_team_report_appends_line(tmp_path, monkeypatch):
    path = tmp_path / "reports.jsonl"
    monkeypatch.setattr(main, "DATA_TEAM_REPORTS", path)
    assert main.data_team_report(DataTeamReport(question=QUESTION, reason="Two checks differ.", sql=VENT_SQL)) == {"saved": True}
    main.data_team_report(DataTeamReport(question="second"))
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [line["question"] for line in lines] == [QUESTION, "second"]
    assert lines[0]["sql"] == VENT_SQL and "time" in lines[0]


def test_data_team_report_rejects_rows_field(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_TEAM_REPORTS", tmp_path / "reports.jsonl")
    response = TestClient(main.app).post("/v1/data-team-report", json={"question": "q", "rows": [{"n": 40}]})
    assert response.status_code == 422
    assert not (tmp_path / "reports.jsonl").exists()
