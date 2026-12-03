"""Round 4: the writer loop's fallback, a retry after an accepted repeat fails to run, unused ungrouped items, an
aggregate named by a GROUP BY ordinal, a column from another per-patient step, patient_summary read as `patients`, and
a pydantic build race."""
import logging
import re
from unittest.mock import MagicMock

import duckdb
import pandas as pd
import pytest

from sql_agent import pydantic_warm
from sql_agent.agent import ask_agent
from sql_agent.state import SQLResponse
from sql_agent.tools.database import read_data, read_data_dictionary
from sql_agent.validator import validate_sql
from sql_agent.validator.repair import fix_group_ordinals, fix_summary_source, fix_ungrouped
from sql_agent.workflow import _agent_loop_gave_up, _reply_cut_off, build_sql_workflow

GOOD = "SELECT COUNT(DISTINCT patient_id) AS patient_count FROM patients"


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    connection.register("frame", read_data())
    connection.execute("CREATE TABLE patients AS SELECT * FROM frame")
    return connection


def rows(con, sql):
    return con.execute(sql).df()


# --- 1. the loop's own faults fall back to the direct call ---------------------------------------------------------


class Server400(Exception):
    pass


@pytest.mark.parametrize("message", [
    "Error code: 400 - {'error': {'code': 400, 'message': 'Cannot continue an assistant message that contains tool calls.'}}",
    "Error code: 500 - {'error': {'code': 500, 'message': 'Context size has been exceeded.'}}",
    "Error code: 500 - {'error': {'message': 'got exception: speculative batch index 3 is not inside the current sub-batch'}}",
])
def test_loop_faults_are_recognised(message):
    assert _agent_loop_gave_up(Server400(message))


def test_an_unrelated_error_is_not_a_loop_fault():
    assert not _agent_loop_gave_up(Server400("Error code: 401 - invalid api key"))


def test_a_cut_off_reply_falls_back_to_the_direct_call():
    agent = MagicMock()
    agent.invoke.side_effect = Server400("Error code: 400 - Cannot continue an assistant message that contains tool calls.")
    direct = MagicMock(return_value=SQLResponse(status="success", sql=GOOD, counted_by="patients"))
    out = ask_agent(build_sql_workflow(agent, direct=direct), "How many patients are there?",
                    dataset=read_data(), data_dictionary=read_data_dictionary())
    assert out.result.status == "success" and direct.call_count == 1


def test_the_message_for_a_cut_off_reply_names_the_length_limit_not_the_context():
    agent = MagicMock()
    agent.invoke.side_effect = Server400("Cannot continue an assistant message that contains tool calls.")
    out = ask_agent(build_sql_workflow(agent), "How many patients are there?",
                    dataset=read_data(), data_dictionary=read_data_dictionary())
    assert out.result.status == "error"
    assert "cut off at the length limit" in out.result.error and "SECUREQUERY_STRUCTURED_MAX_TOKENS" in out.result.error
    assert "context space" not in out.result.error
    assert _reply_cut_off("could not parse response content as the length limit was reached")


def test_a_real_context_overflow_still_says_so():
    agent = MagicMock()
    agent.invoke.side_effect = Server400("Context size has been exceeded.")
    out = ask_agent(build_sql_workflow(agent), "How many patients are there?",
                    dataset=read_data(), data_dictionary=read_data_dictionary())
    assert "ran out of context space" in out.result.error


# --- the intermittent pydantic build race ----------------------------------------------------------------------------


def test_the_build_race_is_retried_once_and_other_errors_are_not():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise AttributeError("type object 'ChatCompletionMessage' has no attribute '__pydantic_core_schema__'")
        return "ok"

    assert pydantic_warm.retry_after_build_race(flaky) == "ok" and len(calls) == 2

    def other():
        raise AttributeError("something else")

    with pytest.raises(AttributeError):
        pydantic_warm.retry_after_build_race(other)


def test_warming_finishes_the_openai_models():
    from openai.types.chat import ChatCompletionMessage

    pydantic_warm.warm_openai_models(force=True)
    assert ChatCompletionMessage.__pydantic_complete__ is True


def test_a_failed_question_reading_is_logged_with_its_error_type(caplog):
    from question.understanding import understand_question

    def boom(system, user):
        raise RuntimeError("model down")

    long_question = "Among patients who stayed at least three days, compare mortality by sex and age band and report each."
    with caplog.at_level(logging.WARNING, logger="sql_agent"):
        assert understand_question(long_question + " x1", boom, owner="round4") is None
    assert any("RuntimeError" in record.getMessage() for record in caplog.records)


# --- 2. an accepted repeat that then fails to run still gets another attempt ---------------------------------------------


def test_an_accepted_repeat_that_fails_to_run_is_retried_while_attempts_remain():
    # "death" in the question and no outcome in the SQL: the grain heuristic objects once and the model repeats the query.
    # The repeat is run without the heuristic. Here it fails to run (BinderException at execution), so a third attempt
    # with the execution error must still be made.
    question = "What is the in-hospital death rate across all patients?"
    runs_but_fails = "SELECT 1 / 0 AS boom FROM patients"
    queue = [GOOD, GOOD, GOOD]  # attempt 1 grain, attempt 2 repeat (accepted), attempt 3 not reached
    agent = MagicMock()
    sqls = []

    def invoke(_input, config=None):
        sqls.append(_input["messages"][0]["content"])
        sql = queue.pop(0) if queue else GOOD
        return {"structured_response": SQLResponse(status="success", sql=sql, counted_by="patients")}

    agent.invoke.side_effect = invoke
    import sql_agent.workflow as workflow

    original = workflow.execute_validated_sql
    state = {"n": 0}

    def flaky_execute(sql):
        state["n"] += 1
        if state["n"] == 1:
            return {"status": "error", "error": "Query execution failed (BinderException).", "columns": [], "rows": [],
                    "row_count": 0}
        return original(sql)

    workflow.execute_validated_sql = flaky_execute
    try:
        out = ask_agent(build_sql_workflow(agent), question, dataset=read_data(), data_dictionary=read_data_dictionary())
    finally:
        workflow.execute_validated_sql = original
    assert agent.invoke.call_count == 3  # the accepted repeat failed to run: one more attempt with the execution error
    assert "DuckDB execution failed" in sqls[2] or "BinderException" in sqls[2]
    assert out.result.status == "success"
    assert runs_but_fails  # (documents the shape of the failure the fake execution stands for)


# --- 3. unused items that vary within a patient are dropped, the patient-level ones grouped ------------------------


UNUSED_FLAGS = """
WITH per_patient AS (
  SELECT patient_id,
         charlson_comorbidity_index,
         icu_length_of_stay_days,
         in_hospital_death,
         CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END AS abnormal_lactate,
         CASE WHEN icu_day <= 3 AND highest_creatinine_mg_dl > 2 THEN 1 ELSE 0 END AS abnormal_creatinine,
         MAX(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) AS lact
  FROM patients
  WHERE admission_sofa_score >= 6
  GROUP BY 1
)
SELECT lact, COUNT(*) AS n, AVG(charlson_comorbidity_index) AS charlson, 100.0 * AVG(in_hospital_death) AS mortality
FROM per_patient
GROUP BY lact
ORDER BY lact
"""


def test_unused_daily_items_are_dropped_and_the_patient_columns_grouped(con):
    fixed = fix_ungrouped(UNUSED_FLAGS)
    assert "abnormal_lactate" not in fixed and "abnormal_creatinine" not in fixed
    assert "charlson_comorbidity_index" in fixed
    result = validate_sql(UNUSED_FLAGS)
    assert result["valid"] and result.get("repaired")
    out = rows(con, result["sql"])  # DuckDB accepts it now
    reference = rows(con, """
        WITH p AS (SELECT patient_id, ANY_VALUE(charlson_comorbidity_index) AS c, MAX(in_hospital_death) AS d,
                          MAX(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) AS lact
                   FROM patients WHERE admission_sofa_score >= 6 GROUP BY patient_id)
        SELECT lact, COUNT(*) AS n, AVG(c) AS charlson, 100.0 * AVG(d) AS mortality FROM p GROUP BY lact ORDER BY lact""")
    assert out["n"].tolist() == reference["n"].tolist()
    assert out["mortality"].round(4).tolist() == reference["mortality"].round(4).tolist()


def test_an_item_that_a_later_step_reads_is_never_dropped():
    sql = UNUSED_FLAGS.replace("SELECT lact, COUNT(*) AS n", "SELECT lact, SUM(abnormal_lactate) AS s, COUNT(*) AS n")
    assert "abnormal_lactate" in fix_ungrouped(sql)  # read downstream: left for the model, not guessed away


def test_the_final_select_is_never_trimmed():
    sql = "SELECT patient_id, lowest_map_mmhg, MAX(in_hospital_death) AS d FROM patients GROUP BY patient_id"
    assert "lowest_map_mmhg" in fix_ungrouped(sql)


def test_dropping_an_item_renumbers_a_numbered_group_by(con):
    sql = """
    WITH p AS (
      SELECT patient_id, icu_day AS d, in_hospital_death, MAX(lowest_map_mmhg) AS m FROM patients GROUP BY 1, 3
    )
    SELECT in_hospital_death, COUNT(*) AS n, AVG(m) AS am FROM p GROUP BY 1
    """
    result = validate_sql(sql)
    assert result["valid"]
    assert rows(con, result["sql"]).shape[0] == 2


# --- 4. a numbered GROUP BY that points at an aggregate ---------------------------------------------------------------


def test_an_ordinal_that_names_an_aggregate_leaves_the_list(con):
    sql = """
    SELECT CASE WHEN age_years < 40 THEN 'young' ELSE 'older' END AS band, COUNT(DISTINCT patient_id) AS n
    FROM patients GROUP BY 1, 2 ORDER BY 1
    """
    fixed = fix_group_ordinals(sql)
    assert re.search(r"GROUP BY\s+1\b(?!\s*,)", fixed)
    result = validate_sql(sql)
    assert result["valid"]
    assert rows(con, result["sql"])["n"].sum() == 100


def test_an_ordinal_group_made_only_of_aggregates_becomes_a_single_row(con):
    fixed = fix_group_ordinals("SELECT COUNT(*) AS n FROM patients GROUP BY 1")
    assert "GROUP BY" not in fixed.upper()
    assert rows(con, fixed)["n"].iloc[0] == len(read_data())


def test_a_window_function_item_is_not_an_aggregate_ordinal():
    sql = "SELECT patient_id, ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day) AS rn FROM patients"
    assert fix_group_ordinals(sql) == sql


# --- 5. a column that another one-row-per-patient step outputs --------------------------------------------------------


CROSS_STEP = """
WITH patient_ventilation_status AS (
  SELECT patient_id, MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS received_ventilation
  FROM patients GROUP BY patient_id
),
cohort AS (
  SELECT patient_id, in_hospital_death, received_ventilation
  FROM patients
  GROUP BY patient_id, in_hospital_death
)
SELECT received_ventilation, COUNT(*) AS n, 100.0 * AVG(in_hospital_death) AS mortality
FROM cohort GROUP BY received_ventilation ORDER BY received_ventilation
"""


def test_a_column_from_another_per_patient_step_is_joined_in(con):
    result = validate_sql(CROSS_STEP)
    assert result["valid"] and result.get("repaired")
    assert "patient_ventilation_status" in result["sql"].lower().split("cohort", 1)[1]
    out = rows(con, result["sql"])
    reference = rows(con, """
        WITH p AS (SELECT patient_id, MAX(in_hospital_death) AS d,
                          MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS r
                   FROM patients GROUP BY patient_id)
        SELECT r, COUNT(*) AS n, 100.0 * AVG(d) AS mortality FROM p GROUP BY r ORDER BY r""")
    assert out["n"].tolist() == reference["n"].tolist()
    assert out["mortality"].round(4).tolist() == reference["mortality"].round(4).tolist()


def test_a_column_that_two_steps_output_is_not_guessed():
    sql = CROSS_STEP.replace(
        "cohort AS (",
        "other_status AS (SELECT patient_id, MAX(mechanical_ventilation) AS received_ventilation FROM patients "
        "GROUP BY patient_id),\ncohort AS (")
    assert not validate_sql(sql)["valid"]


def test_a_step_grouped_coarser_than_a_patient_is_not_given_the_join():
    # the reading step groups by diagnosis: adding a per-patient column to it would split or merge groups, so it is left
    sql = CROSS_STEP.replace("SELECT patient_id, in_hospital_death, received_ventilation",
                             "SELECT primary_diagnosis_category, received_ventilation, COUNT(*) AS k")
    sql = sql.replace("GROUP BY patient_id, in_hospital_death", "GROUP BY primary_diagnosis_category")
    sql = sql.replace("100.0 * AVG(in_hospital_death) AS mortality", "SUM(k) AS mortality")
    assert not validate_sql(sql)["valid"]


def test_a_plain_daily_projection_gets_the_join_without_changing_its_rows(con):
    sql = CROSS_STEP.replace("GROUP BY patient_id, in_hospital_death", "")
    result = validate_sql(sql)
    assert result["valid"]
    # one row per day goes in and one row per day comes out: the join to a one-row-per-patient step only adds a value
    plain = rows(con, result["sql"].replace("SELECT\n  received_ventilation", "SELECT\n  received_ventilation", 1))
    assert plain["n"].sum() == len(read_data())


# --- 6. patient_summary read as `patients` ----------------------------------------------------------------------------


def test_summary_only_columns_read_from_patients_switch_the_table(con, monkeypatch):
    from core.patient_summary import build_patient_summary

    summary = build_patient_summary(read_data(), read_data_dictionary())
    con.register("summary_frame", summary.frame)
    con.execute("CREATE OR REPLACE TABLE patient_summary AS SELECT * FROM summary_frame")
    sql = "SELECT icu_discharge_location, COUNT(*) AS n FROM patients WHERE ever_mechanical_ventilation = 1 AND in_hospital_death = 0 GROUP BY 1"
    fixed = fix_summary_source(sql)
    assert "patient_summary" in fixed and "patients" not in fixed.replace("patient_summary", "")
    assert validate_sql(fixed)["valid"]
    out = rows(con, fixed).sort_values("icu_discharge_location").reset_index(drop=True)
    daily = read_data()
    ever = daily.groupby("patient_id").agg(v=("mechanical_ventilation", "max"), d=("in_hospital_death", "max"),
                                           loc=("icu_discharge_location", "first"))
    reference = ever[(ever.v == 1) & (ever.d == 0)].groupby("loc").size().sort_index()
    assert out["n"].tolist() == reference.tolist()


def test_a_daily_column_keeps_the_raw_table():
    sql = "SELECT AVG(lowest_map_mmhg) AS m FROM patients WHERE ever_mechanical_ventilation = 1"
    assert fix_summary_source(sql) == sql


def test_a_pointless_join_between_patients_and_the_summary_is_dropped():
    sql = ("SELECT s.icu_discharge_location, COUNT(*) AS n FROM patients AS p JOIN patient_summary AS s "
           "ON p.patient_id = s.patient_id WHERE s.ever_mechanical_ventilation = 1 GROUP BY 1")
    fixed = fix_summary_source(sql)
    assert "JOIN" not in fixed.upper() and "patients AS p" not in fixed
    assert validate_sql(fixed)["valid"]


def test_a_query_without_summary_columns_is_left_alone():
    sql = "SELECT sex, COUNT(DISTINCT patient_id) AS n FROM patients GROUP BY sex"
    assert fix_summary_source(sql) == sql


def test_the_summary_block_has_the_where_heading_and_stays_small(monkeypatch):
    import json

    from sql_agent.prefetched_context import build_prefetched_context

    text = build_prefetched_context("How many ventilated patients survived?")
    payload = json.loads(text.split("<prefetched_context>\n", 1)[1].rsplit("\n</prefetched_context>", 1)[0])
    block = payload["patient_summary"]
    assert "ever_mechanical_ventilation" in block["only_in_patient_summary_not_in_patients"]
    assert "columns" not in block
