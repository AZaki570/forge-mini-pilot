"""`how_computed`: the plain-language account of an answer (steps, columns used, assumptions). No model, no data values."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from generalization import harness  # noqa: E402
from question import answer_explanation as ae  # noqa: E402
from question.query_spec import Bands, Change, Condition as C, Consecutive, Recovery, Spec, Measure as M  # noqa: E402
from question.query_spec import apply_question_hints, compile_spec  # noqa: E402
from question_bank import bank  # noqa: E402
from sql_agent.state import CrossCheck, HowComputed, MethodReport, QueryMetadata  # noqa: E402

DEATH = [C(column="in_hospital_death", op="=", value="1")]
KEYS = {"method", "summary", "steps", "columns", "assumptions", "checked_by"}
COLUMN_KEYS = {"name", "meaning", "level", "used_for"}
USES = {"filter", "group", "measure", "outcome", "window", "identifier-not-shown"}


@pytest.fixture(scope="module")
def mounted():
    return harness.mount("synthetic")


def _check_contract(how: dict) -> None:
    assert set(how) == KEYS
    assert how["method"] in {"form", "sql"} and how["summary"]
    assert 3 <= len(how["steps"]) <= ae.MAX_STEPS and all(isinstance(s, str) and s for s in how["steps"])
    assert how["columns"] and all(set(c) == COLUMN_KEYS and c["used_for"] in USES for c in how["columns"])
    assert all(isinstance(a, str) and a for a in how["assumptions"])
    HowComputed(**how)  # the API model accepts it


def _form(spec: Spec, question: str, mounted) -> dict:
    frame, dictionary = mounted
    with harness.active(frame, dictionary):
        hinted = apply_question_hints(spec, question, frame)
        compiled = compile_spec(hinted, frame)
    assert compiled.how_computed is not None
    return compiled.how_computed


def _column(how: dict, name: str) -> dict:
    return next(c for c in how["columns"] if c["name"] == name)


def test_q2_change_between_days(mounted):
    spec = Spec(compare_to_rest=True, cohort=[C(column="icu_length_of_stay_days", op=">=", value="3")],
                changes=[Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="fall", at_least=10),
                         Change(column="highest_creatinine_mg_dl", from_day=1, to_day=3, direction="rise", at_least=0.3)],
                group_by_bands=Bands(column="age_years", edges=[40, 65], labels=["under 40", "40-64", "65 or older"]),
                measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                          M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                          M(kind="percent_patients", conditions=[C(column="mechanical_ventilation", op="=", value="1")], label="pct_vent")])
    how = _form(spec, bank.Q_DETERIORATION, mounted)
    _check_contract(how)
    text = " ".join(how["steps"])
    assert how["method"] == "form"
    assert "day 1 and day 3" in text and "fell" in text and "rose" in text and "Met both" in text
    assert _column(how, "lowest_map_mmhg")["used_for"] == "window"
    assert _column(how, "age_years")["used_for"] == "group"
    assert _column(how, "in_hospital_death")["used_for"] == "outcome"
    assert _column(how, "patient_id")["used_for"] == "identifier-not-shown"
    assert "mean arterial pressure" in _column(how, "lowest_map_mmhg")["meaning"].lower()  # the dictionary's own words
    assert any("at least" in a.lower() for a in how["assumptions"])
    assert any("0 to 100" in a for a in how["assumptions"])


def test_q3_share_of_a_subset(mounted):
    spec = Spec(cohort=[C(column="mechanical_ventilation", op="=", value="1")], group_by=["icu_discharge_location"],
                measures=[M(kind="share_of_subset", conditions=[C(column="in_hospital_death", op="=", value="0")], label="share_pct")])
    how = _form(spec, bank.Q_VENT_SURVIVOR_SHARE, mounted)
    _check_contract(how)
    assert _column(how, "icu_discharge_location")["used_for"] == "group"
    assert any("add up to 100" in s for s in how["steps"])


def test_q4_count_of_criteria(mounted):
    spec = Spec(cohort=[C(column="admission_sofa_score", op=">=", value="6")], cohort_first_days=3, group_by=[],
                measures=[M(kind="count_patients", label="n"), M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                          M(kind="mean_patient", column="charlson_comorbidity_index", label="charlson")])
    how = _form(spec, bank.Q_ABNORMALITY_COUNT, mounted)
    _check_contract(how)
    assert _column(how, "admission_sofa_score")["used_for"] == "filter"
    assert any("how many of these findings" in s for s in how["steps"])


def test_q5_consecutive_run_and_recovery(mounted):
    spec = Spec(group_by=["primary_diagnosis_category"],
                consecutive=Consecutive(conditions=[C(column="lowest_map_mmhg", op="<", value="65"),
                                                     C(column="vasopressor_use", op="=", value="1")], min_days=2),
                recovery=Recovery(conditions=[C(column="lowest_map_mmhg", op=">=", value="65"),
                                              C(column="vasopressor_use", op="=", value="0")], min_days=2),
                measures=[M(kind="count_patients", label="n"), M(kind="recovery_rate", label="rate"),
                          M(kind="mean_days_to_recovery", label="days"),
                          M(kind="percent_among_recovered", conditions=DEATH, label="d1"),
                          M(kind="percent_among_not_recovered", conditions=DEATH, label="d2")], min_patients=3, order="desc")
    how = _form(spec, bank.Q_INSTABILITY_RECOVERY, mounted)
    _check_contract(how)
    text = " ".join(how["steps"])
    assert "in a row" in text and "recovered" in text and "at least 3 patients" in text and "high to low" in text


def test_free_sql_average_by_group(mounted):
    frame, dictionary = mounted
    sql = ("WITH p AS (SELECT patient_id, sex, MAX(age_years) AS age FROM patients GROUP BY patient_id, sex) "
           "SELECT sex, AVG(age) AS mean_age, COUNT(DISTINCT patient_id) AS n FROM p GROUP BY sex")
    with harness.active(frame, dictionary):
        how = ae.explain_answer("What is the average age for each sex?", sql, None, None,
                                ["Ages are per patient."], "Average age by sex, one row per patient.")
    _check_contract(how)
    assert how["method"] == "sql" and how["summary"].startswith("Average age by sex")
    assert _column(how, "sex")["used_for"] == "group" and _column(how, "age_years")["used_for"] == "measure"
    assert any("one row per patient" in s for s in how["steps"]) and "Ages are per patient." in how["assumptions"]


def test_free_sql_percent_with_a_filter(mounted):
    frame, dictionary = mounted
    sql = ("SELECT 100.0 * AVG(in_hospital_death) AS pct FROM (SELECT patient_id, MAX(in_hospital_death) AS in_hospital_death "
           "FROM patients WHERE age_years >= 65 AND icu_day = 1 GROUP BY patient_id)")
    with harness.active(frame, dictionary):
        how = ae.explain_answer("What percent of patients aged 65 or older died?", sql, None, None, [], None)
    _check_contract(how)
    text = " ".join(how["steps"])
    assert "at least 65" in text and _column(how, "age_years")["used_for"] == "filter"
    assert _column(how, "in_hospital_death")["used_for"] == "outcome"


@pytest.mark.parametrize("fixture,column,meaning", [
    ("mimic_daily", "MAP_min", "mean arterial pressure"),
    ("mimic_hours", "hadm_id", None),
])
def test_renamed_columns_take_their_meaning_from_their_own_dictionary(fixture, column, meaning):
    frame, dictionary = harness.mount(fixture)
    name = next(c for c in frame.columns if c.lower() == column.lower())
    sql = f"SELECT AVG({name}) AS m FROM patients"
    with harness.active(frame, dictionary):
        how = ae.explain_answer("What is the average?", sql, None, None, [], None)
    if meaning:
        assert meaning in _column(how, name)["meaning"].lower()
    else:
        assert how is None or _column(how, name)["meaning"]


def test_no_data_values_in_the_text(mounted):
    frame, dictionary = mounted
    spec = Spec(compare_to_rest=True, cohort=[C(column="icu_length_of_stay_days", op=">=", value="3")],
                changes=[Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="fall", at_least=10)],
                measures=[M(kind="mean_patient", column="bmi", label="bmi")])
    how = _form(spec, bank.Q_DETERIORATION, (frame, dictionary))
    blob = json.dumps(how)
    values = {f"{v:.2f}" for v in frame["bmi"].dropna().unique()} | {f"{v:.1f}" for v in frame["highest_creatinine_mg_dl"].dropna().unique()}
    assert not [v for v in values if v in blob and v not in bank.Q_DETERIORATION]


def test_building_never_raises_on_garbage(mounted):
    frame, dictionary = mounted
    assert ae.explain_answer("q", "NOT SQL AT ALL ((", None, None, [], None) is None
    assert ae.explain_answer("q", None, None, None, [], None) is None
    assert ae.explain_answer("q", "SELECT 1", object(), None, [], None) is None
    with harness.active(frame, dictionary):
        assert ae.explain_answer("q", "SELECT 1 AS one", None, None, [], None)["method"] == "sql"


def test_the_check_is_recorded_and_a_failed_check_removes_the_explanation():
    how = {"method": "sql", "summary": "s", "steps": ["a", "b", "c"], "columns": [], "assumptions": [], "checked_by": None}
    agreed = CrossCheck(status="agreed", methods=[MethodReport(name="m", kind="pandas_check", outcome="answered")])
    assert "pandas" in ae.with_checked_by(how, agreed)["checked_by"]
    second_sql = CrossCheck(status="agreed", methods=[MethodReport(name="m", kind="sql_check", outcome="answered")])
    assert "second method" in ae.with_checked_by(how, second_sql)["checked_by"]
    assert ae.with_checked_by(how, CrossCheck(status="disagreed")) is None
    assert ae.with_checked_by(None, agreed) is None
    off = CrossCheck(status="not_checked", category="switched_off")
    assert "switched off" in ae.with_checked_by(how, off)["checked_by"]


def test_the_field_reaches_the_api_json(mounted):
    from sql_agent.result_builder import build_success_final_result

    frame, dictionary = mounted
    sql = "SELECT sex, AVG(age_years) AS a FROM patients GROUP BY sex"
    execution = {"status": "success", "columns": ["sex", "a"], "rows": [{"sex": "F", "a": 50.0}], "row_count": 1, "truncated": False}
    with harness.active(frame, dictionary):
        final = build_success_final_result(question="avg age by sex", sql=sql, tables_used=["patients"], execution=execution,
                                           generation={"explanation": "Average age by sex.", "assumptions": ["One row per patient."],
                                                       "counted_by": "value", "key_columns": ["sex"]})
    payload = json.loads(final.model_dump_json())
    assert set(payload["metadata"]["how_computed"]) == KEYS
    assert QueryMetadata().how_computed is None  # a failed or general answer has none
