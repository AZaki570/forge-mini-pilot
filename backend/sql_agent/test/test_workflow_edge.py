"""Edge-case tests for the writer workflow: repairs, the SQL that actually ran, model cache, and the form route versus
free SQL.
"""
from sql_agent import agent as agent_module
from sql_agent import workflow as wf


def test_verify_repair_keeps_state_and_generation_in_step(monkeypatch):
    monkeypatch.setattr(wf, "validate_sql", lambda sql: {
        "valid": True, "stage": "ok", "repaired": True, "sql": "SELECT 2", "tables_used": []})
    monkeypatch.setattr(wf, "_grain_problem", lambda state, sql: None)
    out = wf.verify_node({"sql": "SELECT 1", "attempts": 1, "generation_response": {"status": "success", "sql": "SELECT 1"}})
    assert out["sql"] == "SELECT 2"
    assert out["generation_response"]["sql"] == "SELECT 2"


def test_execute_node_reports_the_sql_that_actually_ran(monkeypatch):
    monkeypatch.setattr(wf, "execute_validated_sql", lambda sql: {"status": "success", "sql": "SELECT 2", "rows": [], "columns": []})
    out = wf.execute_node({"sql": "SELECT 1"})
    assert out["sql"] == "SELECT 2"
    monkeypatch.setattr(wf, "execute_validated_sql", lambda sql: {"status": "success", "rows": [], "columns": []})
    assert "sql" not in wf.execute_node({"sql": "SELECT 1"})


def test_model_cache_is_not_reused_after_fast_mode_changes(monkeypatch):
    built = []
    monkeypatch.setattr(agent_module, "_build_chat_model", lambda provider: built.append(provider) or object())
    agent_module._create_chat_model.cache_clear()
    monkeypatch.setenv("LLAMA_CPP_FAST", "on")
    first = agent_module.create_chat_model("llama_cpp")
    assert agent_module.create_chat_model("llama_cpp") is first
    monkeypatch.setenv("LLAMA_CPP_FAST", "off")
    assert agent_module.create_chat_model("llama_cpp") is not first
    agent_module._create_chat_model.cache_clear()


def _long_question():
    return ("Among patients aged 65 or older with SOFA at least 8 who had ventilation and vasopressors on the same day "
            "in their first three ICU days, compare the mortality rate and mean ICU length of stay by diagnosis category")


def _spec_and_frame():
    from question.query_spec import Condition as C, Measure as M, Spec
    from sql_agent.tools.database import read_data, read_data_dictionary

    spec = Spec(
        fits=True, group_by=["primary_diagnosis_category"], cohort_first_days=3,
        cohort=[C(column="age_years", op=">=", value="65"), C(column="admission_sofa_score", op=">=", value="8"),
                C(column="mechanical_ventilation", op="=", value="1"), C(column="vasopressor_use", op="=", value="1")],
        measures=[M(kind="percent_patients", conditions=[C(column="in_hospital_death", op="=", value="1")], label="mortality_rate"),
                  M(kind="mean_patient", column="icu_length_of_stay_days", label="mean_icu_los")])
    return spec, read_data(), read_data_dictionary()


def test_a_spec_that_fits_is_compiled_and_the_free_writer_is_never_called():
    from unittest.mock import MagicMock

    from question.query_spec import compile_spec
    from sql_agent.agent import ask_agent
    from sql_agent.workflow import build_sql_workflow

    spec, frame, dictionary = _spec_and_frame()
    generator = MagicMock()
    generator.invoke.side_effect = AssertionError("the free SQL writer must not run when the spec compiles")
    seen = []

    def plan(question):
        seen.append(question)
        return compile_spec(spec, frame).model_dump()

    out = ask_agent(build_sql_workflow(generator, None, plan), _long_question(), dataset=frame, data_dictionary=dictionary)
    assert seen == [_long_question()]
    assert out.result.status == "success", out.result.error
    assert out.result.metadata.sql.startswith("WITH per_patient")
    assert [c.key for c in out.result.data.columns][:1] == ["primary_diagnosis_category"]


def test_spec_is_skipped_on_a_retry_with_feedback_and_a_failed_plan_falls_back_to_free_sql():
    from unittest.mock import MagicMock

    from sql_agent.agent import ask_agent
    from sql_agent.state import SQLResponse
    from sql_agent.workflow import build_sql_workflow

    _, frame, dictionary = _spec_and_frame()
    generator = MagicMock()
    generator.invoke.return_value = {"structured_response": SQLResponse(
        status="success", sql="SELECT COUNT(DISTINCT patient_id) AS patient_count FROM patients", counted_by="patients")}
    calls = []

    def plan(question):
        calls.append(question)
        raise RuntimeError("model down")

    out = ask_agent(build_sql_workflow(generator, None, plan), _long_question(), dataset=frame, data_dictionary=dictionary)
    assert out.result.status == "success" and generator.invoke.called and len(calls) == 1
    calls.clear()
    ask_agent(build_sql_workflow(generator, None, plan), _long_question(), dataset=frame, data_dictionary=dictionary,
              feedback="the other method returned fewer groups")
    assert calls == []  # a cross-check correction goes to the normal writer, never to the form


def test_the_workflow_runs_the_sql_with_the_cohort_flag_applied():
    """The real failing query from the log, through the whole workflow: 3 groups (the cohort), not 8."""
    from pathlib import Path
    from unittest.mock import MagicMock

    from sql_agent.agent import ask_agent
    from sql_agent.state import SQLResponse
    from sql_agent.tools.database import read_data, read_data_dictionary
    from sql_agent.workflow import build_sql_workflow

    sql = """
WITH patient_cohort AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death, icu_length_of_stay_days, charlson_comorbidity_index,
    MAX(CASE WHEN age_years >= 65 AND admission_sofa_score >= 8 AND mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3 THEN 1 ELSE 0 END) AS meets_initial_criteria,
    MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS severe
  FROM patients GROUP BY ALL)
SELECT pc.primary_diagnosis_category, 100.0 * AVG(pc.in_hospital_death) AS mortality_rate,
       AVG(pc.icu_length_of_stay_days) AS avg_los, AVG(pc.charlson_comorbidity_index) AS avg_cci,
       100.0 * AVG(pc.severe) AS pct_severe
FROM patient_cohort AS pc GROUP BY 1 ORDER BY 2 DESC"""
    question = ("Among ICU patients aged 65 or older with an admission SOFA score of at least 8, identify patients who "
                "received mechanical ventilation and vasopressors on the same day within their first three ICU days. Group "
                "these patients by their primary diagnosis category and compare their in-hospital mortality rate, average "
                "ICU length of stay, average Charlson Comorbidity Index, and percentage of patients who experienced severe "
                "oxygenation impairment (PaO2/FiO2 ratio below 100) at any point during their ICU stay.")
    generator = MagicMock()
    generator.invoke.return_value = {"structured_response": SQLResponse(
        status="success", sql=sql, counted_by="value", key_columns=["primary_diagnosis_category"])}
    out = ask_agent(build_sql_workflow(generator), question, dataset=read_data(), data_dictionary=read_data_dictionary())
    assert out.result.status == "success", out.result.error
    assert "meets_initial_criteria = 1" in out.result.metadata.sql.replace("\n", " ")
    assert len(out.result.data.rows) == 3 and generator.invoke.call_count == 1  # applied, no retry spent


def test_a_minimum_group_size_that_nothing_reaches_is_an_answer_with_an_explanation():
    from unittest.mock import MagicMock

    from sql_agent.agent import ask_agent
    from sql_agent.state import SQLResponse
    from sql_agent.tools.database import read_data, read_data_dictionary
    from sql_agent.workflow import build_sql_workflow

    sql = ("SELECT primary_diagnosis_category, COUNT(*) AS n FROM (SELECT DISTINCT patient_id, primary_diagnosis_category "
           "FROM patients WHERE age_years >= 65 AND admission_sofa_score >= 8) GROUP BY 1 HAVING COUNT(*) >= 5000")
    generator = MagicMock()
    generator.invoke.return_value = {"structured_response": SQLResponse(
        status="success", sql=sql, counted_by="patients", key_columns=["primary_diagnosis_category"], n_column="n")}
    out = ask_agent(build_sql_workflow(generator), "Only groups with at least five thousand patients?",
                    dataset=read_data(), data_dictionary=read_data_dictionary())
    assert out.result.status == "success", out.result.error
    assert out.result.data.row_count == 0 and out.result.answer.type == "text"
    assert "minimum-size rule" in out.result.answer.summary and "matched the other conditions" in out.result.answer.summary


class ModelCallLimitExceededError(Exception):
    """Same name as langchain's: the tool loop gave up after repeating the same reply."""


def test_when_the_agent_loop_gives_up_the_structured_reply_is_asked_for_directly():
    from unittest.mock import MagicMock

    from sql_agent.agent import ask_agent
    from sql_agent.state import SQLResponse
    from sql_agent.tools.database import read_data, read_data_dictionary
    from sql_agent.workflow import build_sql_workflow

    agent = MagicMock()
    agent.invoke.side_effect = ModelCallLimitExceededError("run limit (6/6)")
    asked = []

    def direct(user_content):
        asked.append(user_content)
        return SQLResponse(status="success", sql="SELECT COUNT(DISTINCT patient_id) AS n FROM patients", counted_by="patients")

    out = ask_agent(build_sql_workflow(agent, None, None, direct), "How many patients are there?",
                    dataset=read_data(), data_dictionary=read_data_dictionary())
    assert out.result.status == "success", out.result.error
    assert len(asked) == 1 and out.result.data.row_count == 1


def test_without_a_direct_route_or_for_other_errors_the_old_message_is_kept():
    from unittest.mock import MagicMock

    from sql_agent.agent import ask_agent
    from sql_agent.tools.database import read_data, read_data_dictionary
    from sql_agent.workflow import build_sql_workflow

    agent = MagicMock()
    agent.invoke.side_effect = ModelCallLimitExceededError("run limit (6/6)")
    out = ask_agent(build_sql_workflow(agent), "How many patients are there?", dataset=read_data(), data_dictionary=read_data_dictionary())
    assert out.result.error == "Model generation failed (ModelCallLimitExceededError)."
    calls = []

    def direct(user_content):
        calls.append(user_content)
        raise AssertionError("not for unrelated errors")

    other = MagicMock()
    other.invoke.side_effect = RuntimeError("boom")
    out = ask_agent(build_sql_workflow(other, None, None, direct), "How many patients are there?", dataset=read_data(), data_dictionary=read_data_dictionary())
    assert out.result.error == "Model generation failed (RuntimeError)." and calls == []
