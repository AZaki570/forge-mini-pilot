"""The compiled-spec writer through the real cross-check, against the checker's correct per-patient query."""
import json
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest

from llm_checker.agent import GENERATE
from question.query_spec import Condition as C, Measure as M, Spec, compile_spec
from sql_agent.agent import ask_agent
from sql_agent.workflow import build_sql_workflow
from verification.cross_check import cross_check
from verification.llm_checker_side import LlmSqlChecker

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
QUESTION = (
    "Among ICU patients aged 65 or older with an admission SOFA score of at least 8, identify patients who received "
    "mechanical ventilation and vasopressors on the same day within their first three ICU days. Group these patients by "
    "their primary diagnosis category and compare their in-hospital mortality rate, average ICU length of stay, average "
    "Charlson Comorbidity Index, and percentage of patients who experienced severe oxygenation impairment (PaO2/FiO2 "
    "ratio below 100) at any point during their ICU stay."
)
# the checker's own correct query from a real run
CHECKER_SQL = """
WITH patient_cohort AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death, icu_length_of_stay_days, charlson_comorbidity_index,
    MAX(CASE WHEN icu_day <= 3 AND mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS met_vent_vaso_condition,
    MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS experienced_severe_oxygenation
  FROM patients WHERE age_years >= 65 AND admission_sofa_score >= 8
  GROUP BY patient_id, primary_diagnosis_category, in_hospital_death, icu_length_of_stay_days, charlson_comorbidity_index)
SELECT pc.primary_diagnosis_category,
  CAST(SUM(pc.in_hospital_death) AS DOUBLE) * 100.0 / COUNT(pc.patient_id) AS in_hospital_mortality_rate,
  AVG(pc.icu_length_of_stay_days) AS avg_icu_length_of_stay,
  AVG(pc.charlson_comorbidity_index) AS avg_charlson_comorbidity_index,
  CAST(SUM(pc.experienced_severe_oxygenation) AS DOUBLE) * 100.0 / COUNT(pc.patient_id) AS percent_severe_oxygenation_impairment
FROM patient_cohort AS pc WHERE pc.met_vent_vaso_condition = 1
GROUP BY pc.primary_diagnosis_category ORDER BY in_hospital_mortality_rate DESC"""


@pytest.fixture(scope="module")
def frame():
    return pd.read_csv(DATA_DIR / "icu_synthetic_patient_days.csv")


@pytest.fixture(scope="module")
def dictionary():
    return pd.read_csv(DATA_DIR / "data_dictionary.csv")


def _spec(first_days_for_severe=None):
    return Spec(
        fits=True, group_by=["primary_diagnosis_category"], cohort_first_days=3,
        cohort=[C(column="age_years", op=">=", value="65"), C(column="admission_sofa_score", op=">=", value="8"),
                C(column="mechanical_ventilation", op="=", value="1"), C(column="vasopressor_use", op="=", value="1")],
        measures=[
            M(kind="percent_patients", conditions=[C(column="in_hospital_death", op="=", value="1")], label="in_hospital_mortality_rate"),
            M(kind="mean_patient", column="icu_length_of_stay_days", label="average_icu_length_of_stay"),
            M(kind="mean_patient", column="charlson_comorbidity_index", label="average_charlson_index"),
            M(kind="percent_patients", conditions=[C(column="lowest_pao2_fio2_ratio", op="<", value="100")],
              first_days=first_days_for_severe, label="percent_severe_oxygenation")])


def _checker():
    def call(system, user):
        if system == GENERATE:
            return json.dumps({"analysis": "Per patient.", "status": "candidate", "sql": CHECKER_SQL, "grain": "patient",
                               "unit": "patients", "key_columns": ["primary_diagnosis_category"], "n_column": None})
        return json.dumps({"approved": True, "feedback": ""})
    return LlmSqlChecker(call)


def test_the_compiled_answer_agrees_with_the_checkers_correct_query(frame, dictionary):
    spec = _spec()

    def writer(feedback):
        return ask_agent(build_sql_workflow(MagicMock(), None, lambda q: compile_spec(spec, frame).model_dump()),
                         QUESTION, dataset=frame, data_dictionary=dictionary, feedback=feedback).result

    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer, checker=_checker())
    assert result.status == "success", result.error
    assert result.metadata.cross_check.status == "agreed"
    assert len(result.data.rows) == 3 and result.metadata.sql.lstrip().startswith("WITH per_patient")


def test_a_wrong_form_is_still_caught_by_the_checker(frame, dictionary):
    """If the model mis-reads the question the code compiles it faithfully, so the independent check must still object."""
    wrong = _spec().model_copy(update={"cohort": [C(column="age_years", op=">=", value="65")], "cohort_first_days": None})

    def writer(feedback):
        return ask_agent(build_sql_workflow(MagicMock(), None, lambda q: compile_spec(wrong, frame).model_dump()),
                         QUESTION, dataset=frame, data_dictionary=dictionary, feedback=feedback).result

    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer, checker=_checker())
    assert result.metadata.cross_check.status != "agreed"


@pytest.mark.parametrize("checker_unit", ["patients", "value", "percent"])
def test_a_multi_measure_table_is_not_a_unit_disagreement(frame, dictionary, checker_unit):
    """One declared unit cannot describe a table with rates and means side by side, so differing labels are fine."""
    spec = _spec()

    def writer(feedback):
        return ask_agent(build_sql_workflow(MagicMock(), None, lambda q: compile_spec(spec, frame).model_dump()),
                         QUESTION, dataset=frame, data_dictionary=dictionary, feedback=feedback).result

    def call(system, user):
        if system == GENERATE:
            return json.dumps({"analysis": "x", "status": "candidate", "sql": CHECKER_SQL, "grain": "patient",
                               "unit": checker_unit, "key_columns": ["primary_diagnosis_category"], "n_column": None})
        return json.dumps({"approved": True, "feedback": ""})

    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer, checker=LlmSqlChecker(call))
    assert result.metadata.cross_check.status == "agreed", result.metadata.cross_check


def test_two_empty_answers_agree_and_one_empty_answer_does_not(frame, dictionary):
    """Every group below the minimum size: both methods return no rows, which is a valid answer, not a failure."""
    empty_sql = CHECKER_SQL.replace("GROUP BY pc.primary_diagnosis_category", "GROUP BY pc.primary_diagnosis_category HAVING COUNT(*) >= 500")
    spec = _spec().model_copy(update={"min_patients": 500})

    def writer(feedback):
        return ask_agent(build_sql_workflow(MagicMock(), None, lambda q: compile_spec(spec, frame).model_dump()),
                         QUESTION, dataset=frame, data_dictionary=dictionary, feedback=feedback).result

    def checker(sql):
        def call(system, user):
            if system == GENERATE:
                return json.dumps({"analysis": "x", "status": "candidate", "sql": sql, "grain": "patient",
                                   "unit": "patients", "key_columns": ["primary_diagnosis_category"], "n_column": None})
            return json.dumps({"approved": True, "feedback": ""})
        return LlmSqlChecker(call)

    both = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer, checker=checker(empty_sql))
    assert both.status == "success" and both.metadata.cross_check.status == "agreed"
    assert both.data.row_count == 0 and "minimum-size rule" in both.answer.summary
    one = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer, checker=checker(CHECKER_SQL))
    assert one.metadata.cross_check.status != "agreed"


def test_the_checker_reads_the_question_as_a_form_and_computes_it_in_pandas(frame, dictionary):
    """The independent side no longer needs to write SQL: its own reading of the question is run with pandas."""
    from verification.llm_checker_side import SPEC_MARK, spec_check_result

    spec_json = _spec().model_dump_json()
    seen = []

    def model(system, user):
        seen.append(system)
        return spec_json

    from sql_agent.tools.database import use_dataset

    with use_dataset(frame, dictionary):
        result = spec_check_result(QUESTION, frame, model)
    assert result and result.status == "completed" and SPEC_MARK in seen[0] and seen[0].endswith("as a second reader.")
    assert result.execution["row_count"] == 3 and result.candidate.key_columns == ["primary_diagnosis_category"]
    with use_dataset(frame, dictionary):
        assert spec_check_result(QUESTION, frame, model, feedback="try again") is None  # a retry goes to free SQL
        assert spec_check_result("Average age by sex", frame, model) is None  # short questions never use it
        assert spec_check_result("What is the ratio of vasopressor patients to ventilated patients among patients aged 65 or older with SOFA at least 8 in the first three days?", frame, model) is None


def test_whole_pipeline_agrees_when_the_checker_is_a_pandas_reading_of_the_form(frame, dictionary):
    spec = _spec()

    def writer(feedback):
        return ask_agent(build_sql_workflow(MagicMock(), None, lambda q: compile_spec(spec, frame).model_dump()),
                         QUESTION, dataset=frame, data_dictionary=dictionary, feedback=feedback).result

    def model(system, user):  # only the structured reading is ever asked: the free-SQL route is never needed
        assert "[structured reading]" in system, "free SQL should not be needed"
        return spec.model_dump_json()

    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer, checker=LlmSqlChecker(model))
    assert result.status == "success" and result.metadata.cross_check.status == "agreed"
    assert len(result.data.rows) == 3


def test_a_wrong_reading_by_the_checker_is_still_caught(frame, dictionary):
    writer_spec = _spec()
    other = writer_spec.model_copy(update={"cohort": [C(column="age_years", op=">=", value="65")], "cohort_first_days": None})

    def writer(feedback):
        return ask_agent(build_sql_workflow(MagicMock(), None, lambda q: compile_spec(writer_spec, frame).model_dump()),
                         QUESTION, dataset=frame, data_dictionary=dictionary, feedback=feedback).result

    def model(system, user):
        if "[structured reading]" in system:
            return other.model_dump_json()
        raise RuntimeError("no free SQL in this test")

    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer, checker=LlmSqlChecker(model))
    assert result.metadata.cross_check.status != "agreed"


def test_the_checkers_form_request_shares_its_prefix_with_the_writers(frame, dictionary):
    """Same start, different end: the provider's prompt cache can reuse the writer's tokens for the checker's call."""
    from question.query_spec import spec_prompt
    from sql_agent.tools.database import use_dataset
    from verification.llm_checker_side import spec_check_result

    seen = []
    with use_dataset(frame, dictionary):
        writer_prompt = spec_prompt(frame, QUESTION)  # the same question gives both calls the same start
        spec_check_result(QUESTION, frame, lambda system, user: (seen.append(system), _spec().model_dump_json())[1])
    assert seen and seen[0].startswith(writer_prompt) and len(seen[0]) > len(writer_prompt)
