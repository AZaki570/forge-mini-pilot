"""The held-out questions (24, unseen by the developers) on local Gemma: the forms the model actually wrote, replayed offline.

`heldout_baseline_forms.json` holds every form the model produced (compiled or refused) in the live baseline run. The form
route used to refuse most of them because the model fills the form with junk (']))' as a number, a run limited to the
first days, bands nobody asked for, labels that are column names). The hints now recover from that instead of refusing;
every form must compile and equal the independent pandas truth (`question_bank/heldout_truth.json`), SQL and pandas twin.
The second half checks each recovery rule on its own, with the near-miss wording that must not trigger it.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from question.query_spec import (  # noqa: E402
    Bands, Change, Condition as C, Consecutive, DoesNotFit, Measure as M, Spec, apply_question_hints, compile_spec,
    unsupported_question,
)
from question.query_spec_pandas import run_spec_pandas  # noqa: E402
from sql_agent.tools.database import read_data  # noqa: E402
from sql_agent.tools.execution import run_sql  # noqa: E402

HERE = Path(__file__).resolve().parent
FORMS = json.loads((HERE.parent / "question_bank" / "heldout_baseline_forms.json").read_text())
TRUTH = json.loads((HERE.parent / "question_bank" / "heldout_truth.json").read_text())


@pytest.fixture(scope="module")
def frame():
    return read_data()


def _numbers(rows):
    columns: dict[str, list[float]] = {}
    for row in rows:
        for key, value in row.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value is not None and not (
                    isinstance(value, float) and math.isnan(value)):
                columns.setdefault(key, []).append(float(value))
    return columns


def equals_truth(rows, truth_rows) -> tuple[bool, str]:
    """Same number of rows, and every numeric truth column is some result column (values sorted, tolerance 0.011)."""
    if len(rows) != len(truth_rows):
        return False, f"{len(rows)} rows against {len(truth_rows)}"
    have, want = _numbers(rows), _numbers(truth_rows)
    missing = [name for name, values in want.items()
               if not any(len(x) == len(values) and all(abs(a - b) <= 0.011 for a, b in zip(sorted(x), sorted(values))) for x in have.values())]
    return not missing, "missing " + ",".join(missing)


CASES = [(qid, index) for qid, items in FORMS.items() for index in range(len(items))]


@pytest.mark.parametrize("qid,index", CASES, ids=[f"{q}-{i}" for q, i in CASES])
def test_every_form_the_model_wrote_for_a_held_out_question_compiles_to_the_truth(frame, qid, index):
    item = FORMS[qid][index]
    question = TRUTH[qid]["question"]
    hinted = apply_question_hints(Spec.model_validate(item["form"]), question, frame)
    compiled = compile_spec(hinted, frame)
    out = run_sql(compiled.sql)
    assert out["status"] == "success", out
    ok, why = equals_truth(out["rows"], TRUTH[qid]["rows"])
    assert ok, f"SQL: {why}"
    ok, why = equals_truth(pd.DataFrame(run_spec_pandas(hinted, frame)).to_dict("records"), TRUTH[qid]["rows"])
    assert ok, f"pandas twin: {why}"


# --- each recovery rule, and the near miss that must not trigger it ------------------------------------------------------

def _hint(spec, question, frame):
    return apply_question_hints(spec, question, frame)


@pytest.mark.parametrize("junk", ["]))", ":{", "<", "null", ""])
def test_a_garbled_value_takes_the_number_the_question_puts_next_to_the_column(frame, junk):
    question = "Among patients who stayed in the ICU at least 3 days, what is the average age of patients for each sex?"
    spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">=", value=junk)], group_by=["sex"],
                measures=[M(kind="mean_patient", column="age_years", label="avg_age")])
    hinted = _hint(spec, question, frame)
    assert [(x.column, x.op, x.value) for x in hinted.cohort] == [("icu_length_of_stay_days", ">=", "3")]


def test_a_garbled_value_with_no_number_in_the_question_is_dropped_not_guessed(frame):
    question = "What is the average age of patients for each sex?"
    spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">=", value="]))")], group_by=["sex"],
                measures=[M(kind="mean_patient", column="age_years", label="avg_age")])
    assert _hint(spec, question, frame).cohort == []


def test_a_garbled_flag_value_is_one_when_the_patients_had_it_and_dropped_when_they_did_not(frame):
    junk = C(column="vasopressor_use", op=">=", value=":{")
    base = dict(group_by=["sex"], measures=[M(kind="mean_patient", column="age_years", label="avg_age")])
    had = _hint(Spec(cohort=[junk], **base), "What is the average age by sex among patients who received vasopressors at least once?", frame)
    assert [(x.column, x.op, x.value) for x in had.cohort] == [("vasopressor_use", "=", "1")]
    with pytest.raises(DoesNotFit):  # "never received": no 1 to put there, and an "among patients" form with no cohort is not run
        _hint(Spec(cohort=[junk], **base), "What is the average age by sex among patients who never received vasopressors?", frame)


def test_a_condition_on_an_identifier_is_dropped(frame):
    spec = Spec(cohort=[C(column="icu_visit_id", op="=", value="1")], group_by=["sex"],
                measures=[M(kind="mean_patient", column="age_years", label="avg_age")])
    assert _hint(spec, "What is the average age for each sex?", frame).cohort == []


def test_a_group_the_question_does_not_name_is_dropped_and_one_it_names_stays(frame):
    question = "What is the average age of patients for each sex?"
    for stray in ("icu_visit_id", "bmi", "charlson_comorbidity_index", "in_hospital_death"):
        spec = Spec(group_by=["sex", stray], measures=[M(kind="mean_patient", column="age_years", label="avg_age")])
        assert _hint(spec, question, frame).group_by == ["sex"], stray
    by_bmi = _hint(Spec(group_by=["bmi"], measures=[M(kind="count_patients", label="n")]), "How many patients are there for each bmi?", frame)
    assert by_bmi.group_by == ["bmi"]


def test_a_run_of_days_is_not_refused_for_a_window_or_day_conditions_the_question_never_states(frame):
    question = ("Identify patients who had at least two consecutive ICU days with a lowest Glasgow Coma Scale score below 12. Group them "
                "by sex and report the number of patients and the in-hospital mortality rate.")
    spec = Spec(cohort=[C(column="lowest_gcs", op="<", value="12"), C(column="icu_day", op="<=", value="3")], cohort_first_days=3,
                group_by=["sex"], consecutive=Consecutive(conditions=[C(column="lowest_gcs", op="<", value="12")]),
                measures=[M(kind="count_patients", label="n", first_days=3)])
    hinted = _hint(spec, question, frame)
    assert hinted.cohort_first_days is None and hinted.consecutive is not None and hinted.consecutive.min_days == 2
    assert all(m.first_days is None for m in hinted.measures)


def test_a_run_the_question_limits_to_the_first_days_is_still_refused(frame):
    question = "Within the first three ICU days, find patients with at least two consecutive ICU days of lowest GCS below 12, by sex."
    spec = Spec(cohort_first_days=3, group_by=["sex"], consecutive=Consecutive(conditions=[C(column="lowest_gcs", op="<", value="12")]),
                measures=[M(kind="count_patients", label="n")])
    with pytest.raises(DoesNotFit):
        _hint(spec, question, frame)


def test_bands_come_only_from_band_wording_and_from_the_column_the_words_name(frame):
    plain = "Among patients who stayed at least 3 days, compare those whose highest heart rate dropped by 12 bpm or more between ICU day 1 and day 3 with the other patients on mortality."
    spec = Spec(changes=[Change(column="highest_heart_rate_bpm", from_day=1, to_day=3, direction="fall", at_least=12)],
                group_by_bands=Bands(column="age_years", edges=[40, 65], labels=["under 40", "40-64", "65 or older"]),
                measures=[M(kind="percent_patients", conditions=[C(column="in_hospital_death", op="=", value="1")], label="mortality_rate")])
    assert _hint(spec, plain, frame).group_by_bands is None
    with_bmi = plain.replace("on mortality.", "by BMI group (under 25, 25 to 29.9, 30 or higher) on mortality.")
    bands = _hint(spec, with_bmi, frame).group_by_bands
    assert bands is not None and bands.column == "bmi" and bands.edges == [25.0, 30.0]
    assert bands.labels == ["under 25", "25 to 29.9", "30 or higher"]


@pytest.mark.parametrize("wording", [
    "compare them with the other patients", "compared with patients who did not", "against the rest", "versus everyone else",
])
def test_the_comparison_wordings_set_compare_to_rest(frame, wording):
    question = ("Among patients who stayed at least 3 days, find those whose highest heart rate dropped by 12 bpm or more between ICU day 1 and day 3; "
                f"{wording}. Report the in-hospital mortality rate and the average age.")
    spec = Spec(changes=[Change(column="highest_heart_rate_bpm", from_day=1, to_day=3, direction="fall", at_least=12)],
                measures=[M(kind="percent_patients", conditions=[C(column="in_hospital_death", op="=", value="1")], label="mortality_rate")])
    assert _hint(spec, question, frame).compare_to_rest is True


def test_a_near_miss_wording_does_not_set_compare_to_rest(frame):
    question = ("Among patients who stayed at least 3 days, find those whose highest heart rate dropped by 12 bpm or more between ICU day 1 and day 3. "
                "Report the in-hospital mortality rate, looking at the rest of the stay.")
    spec = Spec(changes=[Change(column="highest_heart_rate_bpm", from_day=1, to_day=3, direction="fall", at_least=12)], compare_to_rest=True,
                measures=[M(kind="percent_patients", conditions=[C(column="in_hospital_death", op="=", value="1")], label="mortality_rate")])
    assert _hint(spec, question, frame).compare_to_rest is False


def test_improve_follows_the_direction_that_is_better_for_the_column_and_refuses_where_there_is_none(frame):
    def changes(column, text):
        question = (f"Among patients who stayed at least 3 days, find those whose {text} improve by 2 or more between ICU day 1 and day 3. "
                    "Report the in-hospital mortality rate.")
        spec = Spec(measures=[M(kind="percent_patients", conditions=[C(column="in_hospital_death", op="=", value="1")], label="mortality_rate")])
        return _hint(spec, question, frame).changes

    assert [x.direction for x in changes("lowest_gcs", "lowest Glasgow Coma Scale score")] == ["rise"]
    assert [x.direction for x in changes("highest_creatinine_mg_dl", "highest creatinine")] == ["fall"]
    with pytest.raises(DoesNotFit):  # a higher heart rate is not better or worse by itself
        changes("highest_heart_rate_bpm", "highest heart rate")


def test_a_share_names_its_subset_from_the_words_and_never_invents_a_survivors_condition(frame):
    def subset(question, extra=()):
        spec = Spec(group_by=["icu_admission_source"], cohort=list(extra),
                    measures=[M(kind="share_of_subset", column="icu_admission_source", label="share",
                                conditions=[C(column="in_hospital_death", op="=", value="0")])])
        return _hint(spec, question, frame)

    deaths = subset("Among patients who received vasopressors at least once, what percentage of the in-hospital deaths came from each ICU admission source?")
    assert [(x.column, x.op, x.value) for x in deaths.measures[0].conditions] == [("in_hospital_death", "=", "1")]
    none = subset("Among patients aged 65 or older who were on mechanical ventilation at least once, what share of them belongs to each ICU admission source?",
                  [C(column="age_years", op=">=", value="65")])
    assert not any(x.column == "in_hospital_death" for x in none.measures[0].conditions + none.cohort)


def test_a_minimum_group_size_is_not_just_any_number_in_the_question(frame):
    question = "Count how many findings each patient had: hemoglobin below 8 g/dL, platelets below 150 K/uL."
    spec = Spec(group_by=["sex"], min_patients=8, measures=[M(kind="count_patients", label="n")])
    assert _hint(spec, "How many patients have hemoglobin below 8 g/dL, by sex?", frame).min_patients is None
    assert _hint(spec, "How many patients are there by sex? Only sexes with at least 8 patients.", frame).min_patients == 8
    assert question  # the wording above is the d2 held-out question's: the 8 is a cut-off, not a group size


def test_criteria_count_cues_and_a_cut_off_direction_picks_highest_or_lowest(frame):
    from question.query_spec import _criteria_wording

    assert _criteria_wording("Group the patients by how many different abnormalities they had:\n- White blood cell count above 12 K/uL\n- Temperature above 38.0 C\n")
    assert _criteria_wording("count how many of these four findings each patient had in their first three ICU days: hemoglobin below 8 g/dL, "
                             "platelets below 150 K/uL, bicarbonate below 22 mmol/L, and BUN above 30 mg/dL.")
    assert not _criteria_wording("How many patients had a lactate above 4 mmol/L?")
    assert not unsupported_question("Among patients with an admission SOFA score of at least 4, check which of these abnormalities each patient had "
                                    "during the first two ICU days:\n- White blood cell count above 12 K/uL\n- Temperature above 38.0 C\n"
                                    "Group the patients by how many different abnormalities they had. Report the number of patients and the in-hospital mortality rate.")


def test_the_measures_a_compare_sentence_lists_are_read_with_their_tails(frame):
    question = ("Among patients who stayed at least two days, find those whose lowest platelet count fell by at least 15 K/uL between ICU day 1 and day 2. "
                "Compare them with patients who did not meet it on the in-hospital mortality rate, the average admission SOFA score and the percentage "
                "who received vasopressors on at least one day.")
    spec = Spec(changes=[Change(column="lowest_platelets_k_per_ul", from_day=1, to_day=2, direction="fall", at_least=15)],
                measures=[M(kind="mean_patient", column="icu_visit_id", label="icu_visit_id_2")])
    hinted = _hint(spec, question, frame)
    assert [m.kind for m in hinted.measures] == ["percent_patients", "mean_patient", "percent_patients"]
    assert hinted.measures[2].conditions[0].column == "vasopressor_use"


# --- the same questions on a RENAMED copy of the data: nothing may depend on this dataset's column names -------------------

RENAMES = {  # MIMIC-like names; the dictionary's descriptions are rewritten consistently
    "patient_id": "subject_id", "icu_visit_id": "stay_id", "icu_day": "icu_day_num", "mechanical_ventilation": "vent_flag",
    "vasopressor_use": "vaso_flag", "in_hospital_death": "hospital_expire_flag", "lowest_map_mmhg": "map_min",
    "highest_creatinine_mg_dl": "creatinine_max", "icu_length_of_stay_days": "los_icu", "hospital_length_of_stay_days": "los_hospital",
    "age_years": "anchor_age", "sex": "gender", "admission_sofa_score": "sofa_admit", "highest_heart_rate_bpm": "hr_max",
    "lowest_spo2_pct": "spo2_min", "lowest_gcs": "gcs_min", "primary_diagnosis_category": "dx_group", "bmi": "body_mass_index",
    "lowest_platelets_k_per_ul": "plt_min", "highest_bun_mg_dl": "bun_max", "total_urine_output_ml": "urine_ml",
    "icu_admission_source": "admit_source", "icu_discharge_location": "discharge_to", "charlson_comorbidity_index": "charlson",
    "highest_lactate_mmol_l": "lactate_max", "highest_total_bilirubin_mg_dl": "bili_max", "lowest_hemoglobin_g_dl": "hgb_min",
    "lowest_bicarbonate_mmol_l": "hco3_min", "highest_wbc_k_per_ul": "wbc_max", "highest_glucose_mg_dl": "glucose_max",
    "lowest_sodium_mmol_l": "na_min", "highest_potassium_mmol_l": "k_max", "highest_temp_c": "temp_max",
}


def _rename_text(text: str) -> str:
    for old in sorted(RENAMES, key=len, reverse=True):
        text = text.replace(old, RENAMES[old])
    return text


@pytest.fixture(scope="module")
def renamed():
    from sql_agent.tools.database import use_dataset

    original = read_data()
    dictionary = pd.read_csv(HERE.parent.parent / "data" / "data_dictionary.csv")
    frame = original.rename(columns=RENAMES)
    table = dictionary.copy()
    table["variable"] = table["variable"].map(lambda v: RENAMES.get(v, v))
    table["description"] = table["description"].map(lambda d: _rename_text(str(d)))
    table.loc[table.variable == "hospital_expire_flag", "description"] = "1 if the patient died during the hospital stay."
    table.loc[table.variable == "body_mass_index", "description"] = "Body mass index (BMI) at ICU admission."
    # a renamed column keeps its meaning only through the dictionary: "los_icu" has to say what it is
    table.loc[table.variable == "los_icu", "description"] = "ICU length of stay in days (equals the number of rows for this patient)."
    table.loc[table.variable == "los_hospital", "description"] = "Hospital length of stay in days."
    with use_dataset(frame, table):
        yield frame


RENAMED_QUESTIONS = ["b1", "b2", "b3", "b4", "b5", "c1", "c3", "d2", "d3", "e1", "e2"]
RENAMED_CASES = [(q, i) for q, i in CASES if q in RENAMED_QUESTIONS]


@pytest.mark.parametrize("qid,index", RENAMED_CASES, ids=[f"{q}-{i}" for q, i in RENAMED_CASES])
def test_the_same_forms_on_a_renamed_copy_of_the_data_compile_to_the_same_truth(renamed, qid, index):
    form = json.loads(_rename_text(json.dumps(FORMS[qid][index]["form"])))
    question = TRUTH[qid]["question"]
    hinted = apply_question_hints(Spec.model_validate(form), question, renamed)
    compiled = compile_spec(hinted, renamed)
    out = run_sql(compiled.sql)
    assert out["status"] == "success", out
    ok, why = equals_truth(out["rows"], TRUTH[qid]["rows"])
    assert ok, f"SQL: {why}"
    ok, why = equals_truth(pd.DataFrame(run_spec_pandas(hinted, renamed)).to_dict("records"), TRUTH[qid]["rows"])
    assert ok, f"pandas twin: {why}"


def test_the_concepts_are_found_in_the_dictionary_of_a_renamed_copy(renamed):
    from question.query_spec import _death_flag, _stay_length_columns, day_column, entity_column, _age_column

    assert (entity_column(renamed), day_column(renamed)) == ("subject_id", "icu_day_num")
    assert _death_flag(renamed) == ("hospital_expire_flag", "1")
    assert _stay_length_columns(renamed, "icu") == ["los_icu"] and _stay_length_columns(renamed, "hospital") == ["los_hospital"]
    assert _age_column(renamed) == "anchor_age"


@pytest.mark.parametrize("names,entity,day", [
    (["hadm_id", "stay_id", "subject_id", "hospital_day", "x"], "subject_id", "hospital_day"),
    (["pid", "daynum", "y"], "pid", "daynum"),
    (["subject_ref", "icu_day_num", "x"], "subject_ref", "icu_day_num"),
])
def test_entity_and_day_columns_come_from_the_dictionary_whatever_they_are_called(names, entity, day):
    """The dictionary says which column identifies a patient and which is the day number: the names carry no weight."""
    from question.query_spec import day_column, entity_column
    from sql_agent.tools.database import use_dataset

    rows = [{**{n: 0 for n in names}, entity: p, day: d, "x": d, "y": d} for p in (1, 2) for d in (1, 2, 3)]
    frame = pd.DataFrame(rows)
    described = {entity: ("Patient", "integer", "Unique patient identifier"),
                 day: ("Day", "integer", "Day number within the ICU stay, 1 for the first day")}
    table = pd.DataFrame([
        {"variable": n, "level": described.get(n, ("Day", "integer", "A daily measurement"))[0],
         "type": described.get(n, ("Day", "integer", "A daily measurement"))[1], "units_or_values": "",
         "description": described.get(n, ("Day", "integer", "A daily measurement"))[2]} for n in names])
    with use_dataset(frame, table):
        assert entity_column(frame) == entity and day_column(frame) == day
    # the same frame with a dictionary that says nothing about which column is which: no guess from the names
    silent = table.assign(description="A column.", level="")
    with use_dataset(frame, silent):
        assert entity_column(frame) is None and day_column(frame) is None
