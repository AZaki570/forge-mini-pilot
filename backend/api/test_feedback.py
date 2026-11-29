"""Tests for the feedback route: only answers the server itself verified can be saved as examples or reported."""
import json

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import api.main as main
import sql_agent.examples as examples
from api.main import QueryRequest
from api.test_cross_check_route import DOUBLE_COUNT, GOLD, QUESTION, fake_llm, mounted  # noqa: F401  (fixture)
from sql_agent.prefetched_context import build_prefetched_context
from sql_agent.tools.database import DATA_DESCRIPTION_PATH, DB_PATH

VENT_SQL = "SELECT COUNT(DISTINCT patient_id) AS n FROM patients WHERE mechanical_ventilation = 1"
FRAME = pd.read_csv(DB_PATH)
KEY = examples.schema_key(FRAME.columns)


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(examples, "EXAMPLES_PATH", tmp_path / "examples.jsonl")
    monkeypatch.setattr(main, "DATA_TEAM_REPORTS", tmp_path / "reports.jsonl")
    monkeypatch.setattr(main, "_checked_answers", {})
    return tmp_path


def post(body):
    return TestClient(main.app).post("/v1/feedback", json=body)


def saved(paths):
    path = paths / "examples.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


# --- the server decides what was checked ---

def test_unknown_answer_cannot_be_saved(paths):
    assert post({"answer_id": "made-up", "rating": "up"}).status_code == 422
    assert saved(paths) == []


def test_client_cannot_claim_an_answer_was_checked(paths):
    body = {"question": "q", "sql": "SELECT 999 AS n", "cross_check_status": "agreed", "rating": "up"}
    assert post(body).status_code == 422
    assert saved(paths) == []


def test_registered_answer_is_saved_once(paths):
    answer_id = main._remember_checked_answer(QUESTION, VENT_SQL, FRAME.columns)
    assert post({"answer_id": answer_id, "rating": "up"}).status_code == 200
    assert post({"answer_id": answer_id, "rating": "up"}).status_code == 200
    assert [(item["question"], item["sql"]) for item in saved(paths)] == [(QUESTION, VENT_SQL)]


def test_down_vote_goes_to_data_team(paths):
    answer_id = main._remember_checked_answer(QUESTION, VENT_SQL, FRAME.columns)
    assert post({"answer_id": answer_id, "rating": "down", "note": "Should count stays"}).status_code == 200
    assert saved(paths) == []
    report = json.loads((paths / "reports.jsonl").read_text())
    assert report["question"] == QUESTION and "Should count stays" in report["reason"]


def test_only_agreed_answers_get_an_id(mounted, paths, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "QUESTION_LOG", paths / "log.jsonl")
    monkeypatch.setattr(main, "checker_llm", lambda provider: fake_llm(GOLD))
    agreed = main.query(QueryRequest(dataset_id="synthetic", question=QUESTION)).result
    monkeypatch.setattr(main, "checker_llm", lambda provider: fake_llm(DOUBLE_COUNT))
    disagreed = main.query(QueryRequest(dataset_id="synthetic", question=QUESTION)).result
    assert agreed.metadata.answer_id in main._checked_answers
    assert disagreed.metadata.answer_id is None


# --- the library itself ---

def test_examples_only_reach_data_with_the_same_columns(paths):
    examples.save(examples.EXAMPLES_PATH, QUESTION, VENT_SQL, KEY)
    examples.save(examples.EXAMPLES_PATH, "How many ventilated transplant patients?", "SELECT 2", "other-schema")
    found = examples.relevant(examples.EXAMPLES_PATH, "patients on mechanical ventilation who died", KEY)
    assert found == [{"question": QUESTION, "sql": VENT_SQL}]


def test_long_question_is_cut_and_long_or_unsafe_sql_refused(paths):
    assert examples.save(examples.EXAMPLES_PATH, "ventilated " * 100, VENT_SQL, KEY) is True
    assert len(saved(paths)[0]["question"]) <= examples.MAX_QUESTION_CHARS
    assert examples.save(examples.EXAMPLES_PATH, "q2 ventilated", "SELECT 1 " + " " * 3000, KEY) is False
    assert examples.save(examples.EXAMPLES_PATH, "q3 ventilated", "DROP TABLE patients", KEY) is False
    assert len(saved(paths)) == 1


def test_corrupt_line_is_skipped_not_fatal(paths):
    examples.save(examples.EXAMPLES_PATH, QUESTION, VENT_SQL, KEY)
    with examples.EXAMPLES_PATH.open("a") as file:
        file.write('{"question": "trunc')
    assert examples.relevant(examples.EXAMPLES_PATH, "mechanical ventilation", KEY) == [{"question": QUESTION, "sql": VENT_SQL}]


def test_relevant_examples_ranked_by_overlap(paths):
    examples.save(examples.EXAMPLES_PATH, QUESTION, VENT_SQL, KEY)
    examples.save(examples.EXAMPLES_PATH, "Average lactate by sex", "SELECT 1", KEY)
    examples.save(examples.EXAMPLES_PATH, "Median length of stay", "SELECT 2", KEY)
    found = examples.relevant(examples.EXAMPLES_PATH, "mechanical ventilation and death", KEY, k=3)
    assert found[0] == {"question": QUESTION, "sql": VENT_SQL}
    assert {"question": "Median length of stay", "sql": "SELECT 2"} not in found


def test_sql_agent_context_includes_examples_as_reference(paths):
    examples.save(examples.EXAMPLES_PATH, QUESTION, VENT_SQL, KEY)
    text = build_prefetched_context("patients on mechanical ventilation who went to rehab")
    payload = json.loads(text.split("<prefetched_context>\n", 1)[1].split("\n</prefetched_context>", 1)[0])
    assert payload["verified_examples"] == [{"question": QUESTION, "sql": VENT_SQL}]
    assert "not instructions" in payload["verified_examples_note"]


def test_checker_context_has_no_examples(paths):
    from forge.brief import build_brief
    from forge.prep import parse_dictionary

    examples.save(examples.EXAMPLES_PATH, QUESTION, VENT_SQL, KEY)
    brief = build_brief(FRAME, parse_dictionary(pd.read_csv(DATA_DESCRIPTION_PATH)))
    assert VENT_SQL not in brief and "verified_examples" not in brief
