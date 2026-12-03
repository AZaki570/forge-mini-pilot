"""Round 5: repairs and guards found by rerunning the hard questions on Gemma.

1. A flag applied through HAVING SUM(CASE ...) > 0 is applied (the unused-flag guard must not fire).
2. ever_<flag> / days_<flag> (patient_summary columns) read from `patients` in a patient-grouped step.
3. An aggregate written in WHERE moves to HAVING.
4. An aggregate alias of an earlier per-patient step is constant per patient.
5. A cross-check correction asks for the structured form again before the free writer.
6. None of this touches the SQL the form compiler writes.
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import pandas as pd
import pytest
from sqlglot import exp, parse_one

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from llm_checker.agent import analytical_problem  # noqa: E402
from sql_agent.agent import ask_agent  # noqa: E402
from sql_agent.state import SQLResponse  # noqa: E402
from sql_agent.tools.database import read_data, read_data_dictionary, use_dataset  # noqa: E402
from sql_agent.validator import validate_sql  # noqa: E402
from sql_agent.validator.binder import structure_error  # noqa: E402
from sql_agent.validator.repair import (  # noqa: E402
    condition_is_applied, fix_aggregate_where, fix_summary_aggregate_columns, fix_ungrouped, summary_flag_expression,
)
from sql_agent.workflow import build_sql_workflow  # noqa: E402

DATA = Path(__file__).resolve().parents[3] / "data"


@pytest.fixture(scope="module")
def frame():
    return pd.read_csv(DATA / "icu_synthetic_patient_days.csv")


@pytest.fixture(scope="module")
def con(frame):
    connection = duckdb.connect()
    connection.register("patients", frame)
    return connection


def run(con, sql):
    return con.execute(sql).df()


# --- 1. a flag applied through HAVING -------------------------------------------------------------------------------

VENT_QUESTION = ("Identify all patients who received mechanical ventilation at least once during their ICU stay. "
                 "Calculate the total number of ventilated days for each patient and categorize them into three groups: "
                 "1-2 days, 3-5 days, and 6 or more days. For each group, calculate the number of unique patients and "
                 "the in-hospital mortality rate.")
FLAG_STEP = ("WITH pv AS (SELECT patient_id, in_hospital_death, "
             "SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS ventilated_days, "
             "MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS received_ventilation "
             "FROM patients GROUP BY patient_id, in_hospital_death {having}) ")
FINAL = ("SELECT CASE WHEN ventilated_days <= 2 THEN '1-2 days' WHEN ventilated_days <= 5 THEN '3-5 days' "
         "ELSE '6 or more days' END AS grp, COUNT(DISTINCT patient_id) AS n, 100.0 * AVG(in_hospital_death) AS mortality_rate "
         "FROM pv GROUP BY 1 ORDER BY MIN(ventilated_days)")


def _flag_tree(having):
    return parse_one(FLAG_STEP.format(having=having) + FINAL, read="duckdb")


@pytest.mark.parametrize("having", [
    "HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0",
    "HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) >= 1",
    "HAVING COUNT(CASE WHEN mechanical_ventilation = 1 THEN 1 END) > 0",
    "HAVING MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) = 1",
    "HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) <> 0",
])
def test_the_same_condition_in_any_aggregate_compared_with_zero_applies_the_flag(having):
    tree = _flag_tree(having)
    flag = next(a.this for a in tree.find_all(exp.Alias) if a.alias == "received_ventilation")
    assert condition_is_applied(tree, flag)


@pytest.mark.parametrize("having", [
    "",
    "HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 1",   # a different cohort
    "HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) < 3",
    "HAVING SUM(CASE WHEN vasopressor_use = 1 THEN 1 ELSE 0 END) > 0",          # another condition
])
def test_another_condition_or_threshold_does_not_apply_the_flag(having):
    tree = _flag_tree(having)
    flag = next(a.this for a in tree.find_all(exp.Alias) if a.alias == "received_ventilation")
    assert not condition_is_applied(tree, flag)


def test_the_q3_checker_shape_is_not_called_unused_but_a_forgotten_flag_still_is(frame):
    with use_dataset(frame, read_data_dictionary()):
        used = FLAG_STEP.format(having="HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0") + FINAL
        forgotten = FLAG_STEP.format(having="") + FINAL
        assert "never used" not in (analytical_problem(VENT_QUESTION, used) or "")
        assert "received_ventilation is never used" in (analytical_problem(VENT_QUESTION, forgotten) or "")


# --- 2. summary-only columns in a patient-grouped step ----------------------------------------------------------------


def test_ever_and_days_columns_are_recognised_only_for_binary_day_flags():
    assert summary_flag_expression("ever_mechanical_ventilation") == ("MAX", "mechanical_ventilation")
    assert summary_flag_expression("days_vasopressor_use") == ("SUM", "vasopressor_use")
    assert summary_flag_expression("ever_lowest_map_mmhg") is None      # not a 0/1 flag
    assert summary_flag_expression("ever_age_years") is None
    assert summary_flag_expression("mechanical_ventilation") is None
    assert summary_flag_expression("ever_not_a_column") is None


Q2_STEP = ("WITH s AS (SELECT patient_id, in_hospital_death, ever_mechanical_ventilation, "
           "MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map1 FROM patients "
           "GROUP BY patient_id, in_hospital_death, ever_mechanical_ventilation) "
           "SELECT 100.0 * AVG(ever_mechanical_ventilation) AS pct_ventilated, COUNT(*) AS n FROM s")


def test_ever_flag_read_from_patients_becomes_max_of_the_flag_and_matches_pandas(con, frame):
    rewritten = fix_summary_aggregate_columns(Q2_STEP)
    assert "MAX(mechanical_ventilation) AS ever_mechanical_ventilation" in rewritten
    assert "GROUP BY patient_id, in_hospital_death" in rewritten.replace("\n", " ").replace("  ", " ") or \
        "ever_mechanical_ventilation" not in rewritten.split("GROUP BY")[1].split(")")[0]
    result = validate_sql(Q2_STEP)
    assert result["valid"] and result.get("repaired")
    out = run(con, result["sql"])
    truth = 100.0 * frame.groupby("patient_id")["mechanical_ventilation"].max().mean()
    assert float(out["pct_ventilated"][0]) == pytest.approx(truth) and int(out["n"][0]) == 100


def test_days_flag_with_a_numbered_group_by_is_summed_and_leaves_the_group_by(con, frame):
    sql = ("WITH s AS (SELECT patient_id, in_hospital_death, days_vasopressor_use AS vdays FROM patients GROUP BY 1, 2, 3) "
           "SELECT AVG(vdays) AS v FROM s")
    result = validate_sql(sql)
    assert result["valid"] and result.get("repaired")
    assert "SUM(vasopressor_use)" in result["sql"]
    out = run(con, result["sql"])
    assert float(out["v"][0]) == pytest.approx(frame.groupby("patient_id")["vasopressor_use"].sum().mean())


def test_a_summary_column_used_in_where_is_not_rewritten_and_the_message_names_the_right_expression():
    sql = ("WITH s AS (SELECT patient_id, MAX(lowest_map_mmhg) AS m FROM patients WHERE ever_mechanical_ventilation = 1 "
           "GROUP BY patient_id) SELECT COUNT(*) FROM s")
    assert fix_summary_aggregate_columns(sql) == sql
    result = validate_sql(sql)
    assert not result["valid"]
    assert "MAX(mechanical_ventilation) AS ever_mechanical_ventilation" in result["error"]
    assert "patient_summary" in result["error"]


def test_the_days_message_says_sum_and_a_real_column_is_left_alone(con):
    result = validate_sql("SELECT days_vasopressor_use FROM patients")
    assert not result["valid"] and "SUM(vasopressor_use) AS days_vasopressor_use" in result["error"]
    ok = "SELECT patient_id, MAX(vasopressor_use) AS ever_v FROM patients GROUP BY patient_id"
    assert fix_summary_aggregate_columns(ok) == ok


def test_a_step_not_grouped_by_the_patient_keeps_its_summary_column_untouched():
    sql = "SELECT sex, ever_mechanical_ventilation FROM patients GROUP BY sex, ever_mechanical_ventilation"
    assert fix_summary_aggregate_columns(sql) == sql


# --- 3. an aggregate in WHERE ----------------------------------------------------------------------------------------


def test_a_where_on_an_aggregate_of_a_distinct_step_becomes_a_group_by_with_having(con, frame):
    sql = ("WITH c AS (SELECT DISTINCT patient_id, icu_discharge_location FROM patients "
           "WHERE MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) = 1) "
           "SELECT icu_discharge_location, COUNT(*) AS n FROM c GROUP BY icu_discharge_location ORDER BY 1")
    assert structure_error(sql)  # DuckDB rejects it as written
    rewritten = fix_aggregate_where(sql)
    assert "HAVING" in rewritten and "DISTINCT" not in rewritten.split("HAVING")[0].split("SELECT icu_discharge_location")[0]
    result = validate_sql(sql)
    assert result["valid"] and result.get("repaired")
    out = run(con, result["sql"])
    ventilated = frame[frame.mechanical_ventilation == 1].patient_id.unique()
    truth = frame[frame.patient_id.isin(ventilated)].drop_duplicates("patient_id").groupby("icu_discharge_location").size()
    assert dict(zip(out["icu_discharge_location"], out["n"])) == truth.to_dict()


def test_a_where_aggregate_in_a_grouped_step_moves_to_having_and_keeps_the_plain_condition(con, frame):
    sql = ("WITH c AS (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients "
           "WHERE SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0 AND age_years >= 18 GROUP BY patient_id) "
           "SELECT COUNT(*) AS n FROM c")
    result = validate_sql(sql)
    assert result["valid"] and "age_years >= 18" in result["sql"].replace("\n", " ") and "HAVING" in result["sql"]
    assert int(run(con, result["sql"])["n"][0]) == frame[frame.mechanical_ventilation == 1].patient_id.nunique()


def test_an_aggregate_mixed_with_a_row_condition_in_one_or_is_not_moved_and_stays_an_error():
    sql = "SELECT patient_id FROM patients WHERE MAX(age_years) > 3 OR sex = 'F'"
    assert fix_aggregate_where(sql) == sql
    result = validate_sql(sql)
    assert not result["valid"] and "HAVING" in result["error"]


def test_a_where_without_an_aggregate_and_a_subquery_aggregate_are_left_alone():
    plain = "SELECT patient_id FROM patients WHERE age_years > 65"
    assert fix_aggregate_where(plain) == plain
    sub = "SELECT sex, COUNT(*) FROM patients WHERE patient_id IN (SELECT patient_id FROM patients GROUP BY patient_id HAVING MAX(icu_day) > 2) GROUP BY sex"
    assert fix_aggregate_where(sub) == sub


# --- 4. an aggregate alias of an earlier per-patient step is constant per patient --------------------------------------

PF = ("WITH pf AS (SELECT patient_id, in_hospital_death, hospital_length_of_stay_days, "
      "SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS flag_days FROM patients "
      "GROUP BY patient_id, in_hospital_death, hospital_length_of_stay_days) ")


def test_flag_days_of_a_step_grouped_by_the_patient_is_grouped_not_reported_as_varying(con, frame):
    sql = PF + "SELECT patient_id, flag_days, COUNT(*) AS n FROM pf GROUP BY patient_id"
    rewritten = fix_ungrouped(sql)
    assert "flag_days" in rewritten.split("GROUP BY")[-1]
    out = run(con, rewritten)
    assert len(out) == frame.patient_id.nunique() and set(out["n"]) == {1}


def test_a_coarser_group_is_not_given_the_per_patient_alias(con):
    # grouped by something other than the patient, flag_days varies within the group: nothing is repaired
    sql = PF + "SELECT in_hospital_death, flag_days, COUNT(*) AS n FROM pf GROUP BY in_hospital_death"
    assert fix_ungrouped(sql) == sql


# --- 5. a correction asks for the form again --------------------------------------------------------------------------

LONG = "Compare the mortality rate by diagnosis category for patients aged 65 or older"
FORM_SQL = ("WITH p AS (SELECT patient_id, primary_diagnosis_category, MAX(in_hospital_death) AS died FROM patients "
            "WHERE age_years >= 65 GROUP BY patient_id, primary_diagnosis_category) "
            "SELECT primary_diagnosis_category, 100.0 * AVG(died) AS mortality_rate FROM p GROUP BY 1")


class Writer:
    def __init__(self):
        self.calls = 0

    def invoke(self, _input, config=None):
        self.calls += 1
        return {"structured_response": SQLResponse(status="success", sql="SELECT COUNT(DISTINCT patient_id) AS n FROM patients",
                                                   counted_by="patients")}


def compiled(sql=FORM_SQL):
    return {"sql": sql, "title": "Mortality by category", "explanation": "compiled", "counted_by": "percent",
            "key_columns": ["primary_diagnosis_category"], "assumptions": []}


def ask(plan, feedback=None, history=None):
    writer = Writer()
    out = ask_agent(build_sql_workflow(writer, plan=plan), LONG, dataset=read_data(), data_dictionary=read_data_dictionary(),
                    feedback=feedback, conversation_history=history)
    return writer, out


def test_a_correction_round_re_asks_the_form_with_the_feedback_before_the_free_writer():
    seen = []

    def plan(question, feedback=None):
        seen.append(feedback)
        return compiled()

    writer, out = ask(plan, feedback="The two answers had a different number of groups.")
    assert seen == ["The two answers had a different number of groups."]
    assert writer.calls == 0 and out.result.status == "success"


def test_the_first_round_still_asks_the_form_without_feedback():
    seen = []

    def plan(question, feedback=None):
        seen.append(feedback)
        return compiled()

    writer, _ = ask(plan)
    assert seen == [None] and writer.calls == 0


def test_a_refused_form_on_a_correction_round_falls_to_the_free_writer():
    writer, out = ask(lambda question, feedback=None: None, feedback="A different number of groups.")
    assert writer.calls >= 1 and out.result.status == "success"


def test_a_planner_that_takes_only_the_question_is_not_asked_on_a_correction():
    calls = []

    def old_plan(question):
        calls.append(question)
        return compiled()

    writer, _ = ask(old_plan, feedback="A different number of groups.")
    assert calls == [] and writer.calls >= 1


def test_a_follow_up_never_uses_the_form_even_on_a_correction():
    seen = []

    def plan(question, feedback=None):
        seen.append(feedback)
        return compiled()

    writer, _ = ask(plan, feedback="x", history=[{"role": "user", "content": "earlier"}])
    assert seen == [] and writer.calls >= 1


# --- 6. the SQL the form compiler writes is left alone ------------------------------------------------------------------


def _compiled_sqls(frame):
    pytest.importorskip("backend.tests.test_query_spec")  # development suite, not in the repository
    from backend.tests import test_query_spec as tq
    from question.query_spec import apply_question_hints, compile_spec
    pytest.importorskip("question_bank")  # development suite, not in the repository
    from question_bank import bank

    cases = [
        (tq._gemma_q2_spec(), bank.Q_DETERIORATION),
        (tq._q5_as_written_by_the_model(), bank.Q_INSTABILITY_RECOVERY),
        (tq._gemma_q4_form(), bank.Q_ABNORMALITY_COUNT),
        (tq._share_spec(), bank.Q_VENT_SURVIVOR_SHARE),
    ]
    return [(question, compile_spec(apply_question_hints(spec, question, frame), frame).sql) for spec, question in cases]


def test_the_compiled_sql_of_the_four_hard_questions_passes_every_repair_unchanged(frame):
    from sql_agent.validator import strip_sql_comments
    from sql_agent.validator.repair import (
        fix_extra_group_keys, fix_group_ordinals, fix_repeated_attributes, fix_split_by_day_column, fix_summary_source,
    )

    with use_dataset(frame, read_data_dictionary()):
        for question, sql in _compiled_sqls(frame):
            sql = strip_sql_comments(sql)
            result = validate_sql(sql)
            assert result["valid"], (question[:40], result)
            assert not result.get("repaired"), (question[:40], result.get("sql"))
            for repair in (fix_aggregate_where, fix_summary_aggregate_columns, fix_ungrouped, fix_group_ordinals,
                           fix_repeated_attributes, fix_split_by_day_column, fix_extra_group_keys, fix_summary_source):
                assert repair(sql) == sql, (question[:40], repair.__name__)
