"""Fixes found by the held-out baseline (24 unseen questions on the local model): the checker's trivial per-patient
averages, vital-sign "rate", day-pivot messages, death shares, and the cost of the writer's agent loop."""
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from llm_checker.agent import (
    _question_measures,
    analytical_problem,
    apply_query_rewrites,
)
from sql_agent.tools.database import read_data_dictionary

DATA = Path(__file__).resolve().parents[3] / "data" / "icu_synthetic_patient_days.csv"


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    connection.register("patients", pd.read_csv(DATA))
    return connection


def patients_frame() -> pd.DataFrame:
    return pd.read_csv(DATA).drop_duplicates("patient_id")


# --- 1. the checker's trivial per-patient averages -----------------------------------------------------------------
A2_QUESTION = "Which three primary diagnosis categories have the highest average Charlson comorbidity index?"
A2_CHECKER = (
    "SELECT primary_diagnosis_category, AVG(charlson_comorbidity_index) AS average_charlson_comorbidity_index "
    "FROM patients GROUP BY primary_diagnosis_category ORDER BY average_charlson_comorbidity_index DESC LIMIT 3;"
)
A4_QUESTION = "For each sex, what is the in-hospital mortality rate and the average hospital length of stay?"
A4_CHECKER = (
    "SELECT sex, CAST(SUM(in_hospital_death) AS REAL) * 100.0 / COUNT(DISTINCT patient_id) AS in_hospital_mortality_rate, "
    "AVG(hospital_length_of_stay_days) AS average_hospital_length_of_stay FROM patients GROUP BY 1"
)


def test_a_per_patient_average_straight_off_the_daily_table_is_repaired_before_the_guard(con):
    assert "Repeated patient/visit attributes" in (analytical_problem(A2_QUESTION, A2_CHECKER) or "")
    rewritten, stages = apply_query_rewrites(A2_QUESTION, A2_CHECKER)
    assert "repeated_attributes" in stages and analytical_problem(A2_QUESTION, rewritten) is None
    top = con.execute(rewritten).df()
    truth = patients_frame().groupby("primary_diagnosis_category").charlson_comorbidity_index.mean().nlargest(3)
    assert list(top.primary_diagnosis_category) == list(truth.index)
    assert top.iloc[:, 1].tolist() == pytest.approx(truth.tolist())


def test_a_distinct_patient_count_beside_the_averages_is_repaired_and_matches_the_truth(con):
    rewritten, stages = apply_query_rewrites(A4_QUESTION, A4_CHECKER)
    assert "repeated_attributes" in stages and analytical_problem(A4_QUESTION, rewritten) is None
    got = con.execute(rewritten).df().set_index("sex")
    patients = patients_frame()
    for sex, group in patients.groupby("sex"):
        assert got.loc[sex, "in_hospital_mortality_rate"] == pytest.approx(100.0 * group.in_hospital_death.mean())
        assert got.loc[sex, "average_hospital_length_of_stay"] == pytest.approx(group.hospital_length_of_stay_days.mean())


def test_a_question_about_icu_days_is_not_rewritten_to_one_row_per_patient():
    sql = "SELECT sex, AVG(age_years) AS a FROM patients GROUP BY sex"
    _, stages = apply_query_rewrites("What is the average age per ICU day for each sex across all patient-days?", sql)
    assert "repeated_attributes" not in stages


def test_a_count_of_rows_or_a_daily_column_is_never_wrapped():
    for sql in ("SELECT sex, COUNT(*) FROM patients GROUP BY sex",
                "SELECT sex, AVG(lowest_map_mmhg) FROM patients GROUP BY sex",
                "SELECT sex, COUNT(DISTINCT patient_id) FROM patients GROUP BY sex"):
        _, stages = apply_query_rewrites("What is the number of patients per sex?", sql)
        assert "repeated_attributes" not in stages


# --- 2. "rate" in a vital-sign name is not a percent word ------------------------------------------------------------
@pytest.mark.parametrize("phrase", ["heart rate", "respiratory rate", "pulse rate", "resp rate"])
def test_a_vital_sign_rate_is_not_read_as_a_percent_word(phrase):
    dictionary = read_data_dictionary()
    levels = dict(zip(dictionary.variable, dictionary.level))
    question = (f"among patients with a stay of at least 3 days, identify those whose highest {phrase} dropped by at "
                "least 12 between icu day 1 and day 3 and compare mortality")
    assert [m for m in _question_measures(question, levels) if "heart" in m[0] or "resp" in m[0]] == []


def test_a_mortality_rate_is_still_a_percent_word():
    import re

    from llm_checker.agent import _PERCENT_CUE

    for text in ("mortality rate", "the rate of ventilation", "survival rate by sex"):
        assert re.search(rf"\b{_PERCENT_CUE}\b", text)
    for text in ("heart rate", "respiratory rate", "mean pulse rate", "resp rate"):
        assert not re.search(rf"\b{_PERCENT_CUE}\b", text)


# --- 3. day-pivot values that are never compared get a message that says what to do ----------------------------------
B3_QUESTION = ("For patients who stayed at least three days in the ICU, which ones had their lowest Glasgow Coma Scale "
               "score improve by 2 points or more from ICU day 1 to day 3? Compare these patients against the rest, "
               "split by sex, on the in-hospital mortality rate and the percentage who were on mechanical ventilation.")
B3_CHECKER = """
WITH patient_metrics AS (
    SELECT patient_id, sex, in_hospital_death,
        MAX(CASE WHEN icu_day = 1 THEN lowest_gcs END) AS lowest_gcs_day1,
        MAX(CASE WHEN icu_day = 3 THEN lowest_gcs END) AS lowest_gcs_day3,
        MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS vent_any
    FROM patients GROUP BY patient_id, sex, in_hospital_death HAVING MAX(icu_length_of_stay_days) >= 3
)
SELECT sex, 100.0 * AVG(in_hospital_death) AS in_hospital_mortality_rate, 100.0 * AVG(vent_any) AS vent_pct
FROM patient_metrics GROUP BY 1
"""


def test_unused_day_pivot_values_are_told_to_be_compared_not_filtered_with_equals_one():
    problem = analytical_problem(B3_QUESTION, B3_CHECKER) or ""
    assert "lowest_gcs_day1" in problem and "never compared" in problem
    assert "= 1" not in problem  # a measurement is not a 0/1 flag


def test_day_pivot_values_that_are_compared_downstream_are_not_flagged():
    used = B3_CHECKER.replace(
        "FROM patient_metrics GROUP BY 1",
        "FROM patient_metrics WHERE (lowest_gcs_day3 - lowest_gcs_day1) >= 2 GROUP BY 1")
    problem = analytical_problem(B3_QUESTION, used) or ""
    assert "never compared" not in problem and "never used" not in problem


def test_a_real_forgotten_flag_keeps_its_old_message():
    sql = """
    WITH p AS (SELECT patient_id, sex, in_hospital_death,
        MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS both_flag
        FROM patients GROUP BY patient_id, sex, in_hospital_death)
    SELECT sex, 100.0 * AVG(in_hospital_death) AS mortality FROM p GROUP BY sex"""
    problem = analytical_problem("What is the mortality rate by sex among patients ventilated with vasopressors?", sql) or ""
    assert "both_flag" in problem and "never used" in problem


# --- 4. the deaths as the numerator of a share ----------------------------------------------------------------------
E1_QUESTION = ("Among patients who received vasopressors on at least one ICU day, what percentage of the in-hospital "
               "deaths came from each ICU admission source?")
E1_SQL = """
WITH p AS (SELECT patient_id, icu_admission_source, in_hospital_death,
        MAX(vasopressor_use) AS ever_pressor FROM patients GROUP BY patient_id, icu_admission_source, in_hospital_death),
    deaths AS (SELECT icu_admission_source, COUNT(*) AS n FROM p WHERE ever_pressor = 1 AND in_hospital_death = 1
        GROUP BY icu_admission_source)
SELECT icu_admission_source, 100.0 * n / SUM(n) OVER () AS share_pct FROM deaths ORDER BY share_pct DESC
"""


def test_a_share_of_the_deaths_by_source_does_not_demand_a_death_rate_column():
    problem = analytical_problem(E1_QUESTION, E1_SQL) or ""
    assert "asks for mortality" not in problem


def test_a_real_mortality_question_still_needs_the_outcome():
    sql = "SELECT sex, AVG(age_years) AS age FROM (SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex"
    assert "in_hospital_death" in (analytical_problem("What is the mortality rate for each sex?", sql) or "")


# --- 5. the writer's agent loop: a stuck reply costs one call, then the direct call --------------------------------
class _StuckModel:
    """A tool-calling chat model whose structured reply is malformed every time (a model at temperature 0 repeats)."""

    @staticmethod
    def build():
        from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
        from langchain_core.messages import AIMessage
        from langchain_core.outputs import ChatGeneration, ChatResult

        class Counting(FakeMessagesListChatModel):
            calls: int = 0

            def bind_tools(self, tools, **kwargs):
                return self

            def _generate(self, messages, stop=None, run_manager=None, **kwargs):
                object.__setattr__(self, "calls", self.calls + 1)
                bad = AIMessage(content="", tool_calls=[{"name": "SQLResponse", "args": {"status": "bogus"},
                                                         "id": f"call{self.calls}"}])
                return ChatResult(generations=[ChatGeneration(message=bad)])

        return Counting(responses=[AIMessage(content="x")])


@pytest.mark.parametrize("limit,expected", [(1, 1), (2, 2), (3, 3)])
def test_the_generator_loop_spends_at_most_its_limit_of_calls_on_a_stuck_reply(monkeypatch, limit, expected):
    import sql_agent.agent as agent

    monkeypatch.setattr(agent, "GENERATOR_MODEL_CALL_LIMIT", limit)
    model = _StuckModel.build()
    generator = agent.create_sql_generator(model=model)
    with pytest.raises(Exception) as caught:
        generator.invoke({"messages": [("user", "How many patients are there?")]})
    assert type(caught.value).__name__ == "ModelCallLimitExceededError"
    assert model.calls == expected


def test_the_default_limit_is_one_call_and_the_stuck_loop_then_falls_to_one_direct_call(monkeypatch):
    import sql_agent.agent as agent
    from sql_agent.agent import ask_agent
    from sql_agent.state import SQLResponse
    from sql_agent.tools.database import read_data
    from sql_agent.workflow import build_sql_workflow

    monkeypatch.delenv("SECUREQUERY_GENERATOR_CALL_LIMIT", raising=False)
    from sql_agent import config

    assert config._generator_call_limit() == 1
    monkeypatch.setattr(agent, "GENERATOR_MODEL_CALL_LIMIT", config._generator_call_limit())
    model = _StuckModel.build()
    asked = []

    def direct(user_content):
        asked.append(user_content)
        return SQLResponse(status="success", sql="SELECT AVG(bmi) AS avg_bmi FROM (SELECT DISTINCT patient_id, bmi FROM patients)",
                           counted_by="value")

    out = ask_agent(build_sql_workflow(agent.create_sql_generator(model=model), None, None, direct),
                    "What is the average body mass index of patients?", dataset=read_data(),
                    data_dictionary=read_data_dictionary())
    assert out.result.status == "success", out.result.error
    assert model.calls == 1 and len(asked) == 1  # two model calls in all, not four to six


def test_the_call_limit_setting_is_read_from_the_environment(monkeypatch):
    from sql_agent import config

    monkeypatch.setenv("SECUREQUERY_GENERATOR_CALL_LIMIT", "3")
    assert config._generator_call_limit() == 3
    monkeypatch.setenv("SECUREQUERY_GENERATOR_CALL_LIMIT", "0")
    assert config._generator_call_limit() == 1
    monkeypatch.setenv("SECUREQUERY_GENERATOR_CALL_LIMIT", "many")
    assert config._generator_call_limit() == 1


# --- 6. a threshold on the NUMBER OF DAYS of a treatment is a per-patient SUM of the flag ---------------------------
F3_QUESTION = "How many patients were on mechanical ventilation for more than two ICU days?"
F3_CHECKER_WRONG = ("SELECT COUNT(DISTINCT T1.patient_id) FROM patients AS T1 WHERE T1.icu_length_of_stay_days > 2 "
                    "HAVING MAX(CASE WHEN T1.mechanical_ventilation = 1 THEN 1 ELSE 0 END) = 1")
F3_WRITER = "SELECT COUNT(DISTINCT T2.patient_id) AS count FROM patient_summary AS T2 WHERE T2.days_mechanical_ventilation > 2"


def test_a_stay_length_filter_for_days_on_a_treatment_is_rejected_with_the_right_pattern():
    problem = analytical_problem(F3_QUESTION, F3_CHECKER_WRONG) or ""
    assert "never counts the days mechanical_ventilation was on" in problem and "SUM(CASE WHEN" in problem


def test_the_per_patient_sum_and_the_summary_days_column_are_accepted(con):
    from question.recipes import RECIPES

    recipe = next(r for r in RECIPES if r.name == "flag_days_threshold")
    truth = int((pd.read_csv(DATA).groupby("patient_id").mechanical_ventilation.sum() > 2).sum())
    for sql in (recipe.writer_sql, recipe.checker_sql):
        sql = sql.replace("<flag>", "mechanical_ventilation").replace("<entity>", "patient_id").replace("<day>", "icu_day")
        assert analytical_problem(F3_QUESTION, sql) is None
        assert int(con.execute(sql).fetchone()[0]) == truth
    assert analytical_problem(F3_QUESTION, F3_WRITER) is None  # the writer's own summary-column SQL


def test_other_questions_are_not_touched_by_the_days_of_a_treatment_guard():
    for question in ("How many patients had a stay of more than two ICU days?",
                     "What is the average age of patients on mechanical ventilation?"):
        sql = "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE icu_length_of_stay_days > 2"
        assert "never counts the days" not in (analytical_problem(question, sql) or "")


# --- one figure asked for, one row per patient returned ------------------------------------------------------------
F2_QUESTION = "What is the average age of patients who did not survive?"
F2_WRITER = "SELECT AVG(T1.age_years) AS avg_age FROM patients AS T1 WHERE T1.in_hospital_death = 1 GROUP BY T1.patient_id"


def test_a_single_figure_grouped_by_patient_becomes_one_overall_figure(con):
    rewritten, stages = apply_query_rewrites(F2_QUESTION, F2_WRITER)
    assert stages[:2] == ["single_figure", "repeated_attributes"]
    got = con.execute(rewritten).df()
    died = patients_frame()[lambda d: d.in_hospital_death == 1]
    assert len(got) == 1 and got.iloc[0, 0] == pytest.approx(died.age_years.mean())


def test_a_grouped_question_keeps_its_grouping():
    for question, sql in (
        ("What is the average age for each sex?", "SELECT sex, AVG(age_years) FROM patients GROUP BY sex"),
        ("What is the average age of each patient?", "SELECT AVG(age_years) FROM patients GROUP BY patient_id"),
        ("What is the average age of patients per sex?", "SELECT AVG(age_years) FROM patients GROUP BY patient_id"),
    ):
        _, stages = apply_query_rewrites(question, sql)
        assert "single_figure" not in stages
