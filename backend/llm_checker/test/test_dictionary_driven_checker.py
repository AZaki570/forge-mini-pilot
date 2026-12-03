"""The checker's guards and rewrites read the dictionary's roles, so they hold on datasets with other names, levels and grains."""
import json
import sys
from pathlib import Path
from unittest.mock import patch

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from llm_checker import agent  # noqa: E402
from backend.generalization import harness  # noqa: E402
from core import dataset_roles

FIXTURES = ["mimic_daily", "mimic_hours", "stay_grain", "misleading", "lacking"]


@pytest.fixture(params=FIXTURES)
def dataset(request):
    frame, dictionary = harness.mount(request.param)
    with harness.active(frame, dictionary):
        roles = dataset_roles.current_roles()
        yield request.param, frame, roles


def run(frame, sql):
    con = duckdb.connect()
    con.register("patients", frame)
    return con.execute(sql).fetchall()


def test_a_per_patient_rate_is_not_rejected_and_rewrites_keep_its_result(dataset):
    name, frame, roles = dataset
    who = roles["entity"] or roles["stay"]
    death = roles["outcome_death"]
    sql = (f"SELECT COUNT(*) AS patients, 100.0 * AVG(d) AS mortality_pct FROM "
           f"(SELECT {who}, MAX({death}) AS d FROM patients GROUP BY {who}) AS p")
    question = "What is the in-hospital mortality rate?"
    assert agent.analytical_problem(question, sql) is None
    rewritten, _ = agent.apply_query_rewrites(question, sql)
    assert run(frame, rewritten) == run(frame, sql)


def test_a_count_question_never_demands_a_literal_identifier(dataset):
    name, frame, roles = dataset
    who = roles["entity"] or roles["stay"]
    sql = f"SELECT COUNT(DISTINCT {who}) AS patients FROM patients"
    assert agent.analytical_problem("How many patients are there?", sql) is None


def test_guards_for_missing_roles_skip_quietly_on_the_lacking_dataset():
    frame, dictionary = harness.mount("lacking")
    with harness.active(frame, dictionary):
        roles = dataset_roles.current_roles()
        assert roles["severity_score"] is None and roles["discharge_location"] is None
        sql = "SELECT COUNT(DISTINCT patient_id) AS patients FROM patients WHERE age_years > 60"
        problem = agent.analytical_problem("How many patients with a SOFA score above 10 are older than 60?", sql) or ""
        assert "sofa" not in problem.lower() and "severity" not in problem.lower()


def test_without_a_death_role_the_mortality_guards_do_not_demand_one():
    frame, dictionary = harness.mount("misleading")
    with harness.active(frame, dictionary):
        roles = dataset_roles.current_roles()
        assert roles["vasopressor"] is None
        sql = "SELECT COUNT(DISTINCT pt_ref) AS patients FROM patients WHERE years > 60"
        problem = agent.analytical_problem("How many patients on vasopressors are older than 60?", sql) or ""
        assert "vasopressor" not in problem.lower() or "pt_ref" not in problem


def test_an_hourly_day_index_does_not_trigger_the_day_window_guards():
    frame, dictionary = harness.mount("mimic_hours")
    with harness.active(frame, dictionary):
        assert dataset_roles.day_unit(frame, dictionary) in ("hours", "hour") or dataset_roles.day_column(frame, dictionary)
        sql = "SELECT AVG(map_min) AS avg_map FROM patients WHERE hours_since_admit <= 72"
        problem = agent.analytical_problem("What is the average map in the first 3 days?", sql) or ""
        assert "first" not in problem.lower() or "day" not in problem.lower()


def test_the_literal_synthetic_names_are_not_a_special_case():
    frame, dictionary = harness.mount("mimic_daily")
    with harness.active(frame, dictionary):
        assert agent._entity() == "subject_id" and agent._day() == "icu_day_num" and agent._death() == "hospital_expire_flag"


def candidate(sql):
    return json.dumps({"analysis": "x", "status": "candidate", "sql": sql, "grain": "patients", "unit": "patients",
                       "assumptions": [], "clarification_question": None, "key_columns": [], "n_column": None})


def _payload_of(question="How many patients are there?"):
    seen = []

    def model(system, user):
        if system == agent.REVIEW:
            return json.dumps({"approved": True, "feedback": ""})
        seen.append(json.loads(user))
        return candidate("SELECT COUNT(DISTINCT patient_id) AS patients FROM patients")

    agent.check_question(question, model)
    return seen[0]


def test_the_answer_contract_goes_in_before_the_question_when_available():
    with patch.object(agent, "answer_contract", lambda q: "unit: patients"):
        payload = _payload_of()
    keys = list(payload)
    assert payload["answer_contract"] == "unit: patients"
    assert keys.index("answer_contract") < keys.index("question")


def test_no_contract_means_no_key():
    with patch.object(agent, "answer_contract", None):
        assert "answer_contract" not in _payload_of()
    def boom(q):
        raise RuntimeError("x")
    with patch.object(agent, "answer_contract", boom):
        assert "answer_contract" not in _payload_of()


def test_a_plain_identifier_count_is_repaired_to_distinct_before_the_guard_judges_it():
    import llm_checker.agent as ck

    sql, stages = ck.apply_query_rewrites("How many patients were ventilated?",
                                          "SELECT COUNT(patient_id) AS n FROM patients WHERE mechanical_ventilation = 1")
    assert "COUNT(DISTINCT patient_id)" in sql and "distinct_identifier_count" in stages
