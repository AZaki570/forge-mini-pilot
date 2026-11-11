import json

import pytest
from fastapi.testclient import TestClient

import api.main as main
import sql_agent.examples as examples
from sql_agent.prefetched_context import build_prefetched_context

VENT_SQL = "SELECT COUNT(DISTINCT patient_id) AS n FROM patients WHERE mechanical_ventilation = 1"


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(examples, "EXAMPLES_PATH", tmp_path / "examples.jsonl")
    monkeypatch.setattr(main, "DATA_TEAM_REPORTS", tmp_path / "reports.jsonl")
    return tmp_path


def post(body):
    return TestClient(main.app).post("/v1/feedback", json=body)


def feedback(**changes):
    return {"question": "How many patients were ventilated?", "sql": VENT_SQL, "cross_check_status": "agreed",
            "rating": "up", "note": None} | changes


def test_only_agreed_answers_can_be_saved(paths):
    assert post(feedback()).status_code == 200
    for status in ("disagreed", "not_checked"):
        assert post(feedback(cross_check_status=status)).status_code == 422
    saved = [json.loads(line) for line in (paths / "examples.jsonl").read_text().splitlines()]
    assert [(line["question"], line["sql"]) for line in saved] == [("How many patients were ventilated?", VENT_SQL)]


def test_same_example_is_saved_once(paths):
    post(feedback())
    post(feedback())
    assert len((paths / "examples.jsonl").read_text().splitlines()) == 1


def test_down_vote_goes_to_data_team(paths):
    assert post(feedback(rating="down", note="Should count stays")).status_code == 200
    assert not (paths / "examples.jsonl").exists()
    report = json.loads((paths / "reports.jsonl").read_text())
    assert report["question"] == "How many patients were ventilated?"
    assert "Should count stays" in report["reason"]


def test_feedback_rejects_extra_fields(paths):
    assert post(feedback(rows=[{"n": 40}])).status_code == 422


def test_relevant_examples_ranked_by_overlap(paths):
    examples.save(examples.EXAMPLES_PATH, "How many patients were ventilated?", VENT_SQL)
    examples.save(examples.EXAMPLES_PATH, "Average lactate by sex", "SELECT 1")
    examples.save(examples.EXAMPLES_PATH, "Median length of stay", "SELECT 2")
    found = examples.relevant(examples.EXAMPLES_PATH, "how many ventilated patients died", k=3)
    assert found[0] == {"question": "How many patients were ventilated?", "sql": VENT_SQL}
    assert {"question": "Median length of stay", "sql": "SELECT 2"} not in found  # no shared words


def test_sql_agent_context_includes_examples(paths):
    examples.save(examples.EXAMPLES_PATH, "How many patients were ventilated?", VENT_SQL)
    text = build_prefetched_context("how many ventilated patients went to rehab")
    payload = json.loads(text.split("<prefetched_context>\n", 1)[1].split("\n</prefetched_context>", 1)[0])
    assert payload["verified_examples"] == [{"question": "How many patients were ventilated?", "sql": VENT_SQL}]


def test_checker_context_has_no_examples(paths):
    import pandas as pd
    from forge.brief import build_brief
    from forge.prep import parse_dictionary
    from sql_agent.tools.database import DATA_DESCRIPTION_PATH, DB_PATH

    examples.save(examples.EXAMPLES_PATH, "How many patients were ventilated?", VENT_SQL)
    brief = build_brief(pd.read_csv(DB_PATH), parse_dictionary(pd.read_csv(DATA_DESCRIPTION_PATH)))
    assert VENT_SQL not in brief and "verified_examples" not in brief
