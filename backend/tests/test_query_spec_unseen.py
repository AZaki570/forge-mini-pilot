"""The form route on questions it was NOT tuned on, and on near-miss wordings that must not trigger a wording override.

The four hard questions (a change between two days, a share of survivors, a count of criteria, a run of days) were the
development set. Here the same shapes get different columns, numbers, days and phrasing, and every result is compared with
an independent pandas calculation written in the test (SQL and the pandas twin must both equal it). The negative tests are
the other half: the writer and the independent checker run the SAME hint rules, so a rule that fires on wording it was not
written for gives both of them the same wrong form and they agree. Each override therefore has a near-miss that must not
fire it (or must refuse the form), and a rule that already agrees with the model must stay silent.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from question.query_spec import (  # noqa: E402
    Change, Condition as C, Consecutive, DoesNotFit, Measure as M, Spec, apply_question_hints, compile_spec, cue_groups,
    form_handles_wording, model_gave_up, spec_model_for, spec_prompt, unsupported_question, use_spec_columns, spec_schema,
)
from question.query_spec import _extremes_from_wording  # noqa: E402
from question.query_spec_pandas import run_spec_pandas  # noqa: E402
from sql_agent.tools.database import read_data  # noqa: E402
from sql_agent.tools.execution import run_sql  # noqa: E402

DEATH = [C(column="in_hospital_death", op="=", value="1")]


@pytest.fixture(scope="module")
def frame():
    return read_data()


# --- independent pandas truth -------------------------------------------------------------------------------------------

def per_patient(frame):
    return frame.groupby("patient_id").agg(
        sex=("sex", "first"), age=("age_years", "first"), death=("in_hospital_death", "first"),
        sofa=("admission_sofa_score", "first"), stay=("icu_length_of_stay_days", "first"),
        source=("icu_admission_source", "first"), dx=("primary_diagnosis_category", "first"))


def on_day(frame, column, day):
    return frame[frame.icu_day == day].groupby("patient_id")[column].max()


def moved(frame, column, d1, d2, direction, size):
    """True for the patients whose `column` rose / fell by at least `size` from day d1 to day d2 (both days recorded)."""
    a, b = on_day(frame, column, d1), on_day(frame, column, d2)
    diff = (b - a) if direction == "rise" else (a - b)
    return (diff >= size).reindex(frame.patient_id.unique()).fillna(False).astype(bool)


def longest_run(days) -> int:
    best = current = 0
    previous = None
    for day in sorted(set(days)):
        current = current + 1 if previous is not None and day == previous + 1 else 1
        best, previous = max(best, current), day
    return best


def runs_at_least(frame, mask, length):
    kept = frame[mask]
    return {p for p, rows in kept.groupby("patient_id") if longest_run(rows.icu_day.tolist()) >= length}


def result_rows(compiled_sql):
    out = run_sql(compiled_sql)
    assert out["status"] == "success", out
    return pd.DataFrame(out["rows"])


def table(frame_like, key_count):
    """{keys: (values...)} by position, rounded: the first `key_count` columns are the keys."""
    rows = {}
    for row in frame_like.itertuples(index=False):
        values = list(row)
        rows[tuple(str(v) for v in values[:key_count])] = tuple(round(float(v), 4) for v in values[key_count:])
    return rows


def through_the_whole_route(spec, question, frame, key_count):
    """hints -> compile -> SQL and the pandas twin; both tables, by position."""
    hinted = apply_question_hints(spec, question, frame)
    compiled = compile_spec(hinted, frame)
    return hinted, table(result_rows(compiled.sql), key_count), table(run_spec_pandas(hinted, frame), key_count)


def group_truth(frame, member_mask, keys, label, measures):
    """{(label, *keys): (*measures, patient count)} for the patients in `member_mask`, grouped by `keys` columns."""
    people = per_patient(frame)
    out = {}
    for who, mask in label.items():  # {"Met": bool series, "Did not meet": bool series}
        chosen = people[member_mask & mask]
        for key, group in (chosen.groupby(keys) if keys else [((), chosen)]):
            key = key if isinstance(key, tuple) else (key,)
            out[(who, *map(str, key))] = (*[round(float(f(group)), 4) for f in measures], float(len(group)))
    return out


mortality = lambda g: 100.0 * g.death.mean()  # noqa: E731
mean_sofa = lambda g: g.sofa.mean()  # noqa: E731
mean_stay = lambda g: g.stay.mean()  # noqa: E731


def split_keys(table_, key_count):
    return {k: v for k, v in table_.items()}


# --- unseen change-between-days questions -------------------------------------------------------------------------------

Q_HEART_RATE = ("Among patients who stayed in the ICU for at least four days, identify those whose highest heart rate increased by at "
                "least 5 bpm between ICU day 2 and day 4. Compare these patients against patients who did not meet this criterion. "
                "For each group, calculate the in-hospital mortality rate and the average admission SOFA score. Stratify the results by sex.")


def test_a_heart_rate_rise_between_day_2_and_day_4_compared_by_sex(frame):
    spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">", value="4")], group_by=["sex"],
                changes=[Change(column="highest_heart_rate_bpm", from_day=2, to_day=4, direction="rise", at_least=5)],
                compare_to_rest=True,
                measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                          M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa")])
    hinted, sql, pandas_ = through_the_whole_route(spec, Q_HEART_RATE, frame, key_count=2)
    people = per_patient(frame)
    met = moved(frame, "highest_heart_rate_bpm", 2, 4, "rise", 5).reindex(people.index)
    truth = group_truth(frame, people.stay >= 4, ["sex"], {"Met": met, "Did not meet": ~met}, [mortality, mean_sofa])
    assert sql == pandas_ == truth
    assert [(x.column, x.op, x.value) for x in hinted.cohort] == [("icu_length_of_stay_days", ">=", "4")]  # '> 4' follows 'at least four'


def test_the_model_picking_another_column_for_the_change_is_overridden_by_the_words(frame):
    wrong = Spec(cohort=[C(column="icu_length_of_stay_days", op=">=", value="4")], group_by=["sex"],
                 changes=[Change(column="lowest_spo2_pct", from_day=2, to_day=4, direction="rise", at_least=5)],
                 compare_to_rest=True, measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate")])
    hinted = apply_question_hints(wrong, Q_HEART_RATE, frame)
    assert [x.column for x in hinted.changes] == ["highest_heart_rate_bpm"]


Q_RESP_BANDS = ("Among patients who stayed in the ICU for at least four days, identify those whose highest respiratory rate dropped by "
                "at least 2 breaths per minute between ICU day 2 and day 4. Compare these patients against patients who did not meet "
                "this criterion. For each group, calculate the in-hospital mortality rate and the average ICU length of stay. "
                "Further stratify the results by age groups: under 50, 50-69, and 70 or older.")


def test_a_respiratory_rate_fall_with_different_age_bands(frame):
    spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">=", value="4")],
                changes=[Change(column="highest_resp_rate_per_min", from_day=2, to_day=4, direction="fall", at_least=2)],
                compare_to_rest=True,
                measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_stay")])
    hinted, sql, pandas_ = through_the_whole_route(spec, Q_RESP_BANDS, frame, key_count=2)
    assert hinted.group_by_bands is not None and hinted.group_by_bands.edges == [50.0, 70.0]
    labels = list(hinted.group_by_bands.labels)
    assert labels == ["under 50", "50-69", "70 or older"]
    people = per_patient(frame)
    met = moved(frame, "highest_resp_rate_per_min", 2, 4, "fall", 2).reindex(people.index)
    band = pd.cut(people.age, [-1, 50, 70, 999], right=False, labels=labels)
    truth = {}
    for who, mask in (("Met", met), ("Did not meet", ~met)):
        chosen = people[(people.stay >= 4) & mask]
        for name, group in chosen.groupby(band[chosen.index], observed=True):
            truth[(who, str(name))] = (round(mortality(group), 4), round(mean_stay(group), 4), float(len(group)))
    assert sql == pandas_ == truth


def test_a_change_without_a_comparison_is_only_the_patients_who_met_it(frame):
    question = ("Among patients who stayed in the ICU for at least two days, identify those whose lowest SpO2 increased by at least 3 "
                "percentage points between ICU day 1 and day 2. For each sex, calculate the number of patients and the in-hospital "
                "mortality rate.")
    spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">=", value="2")], group_by=["sex"],
                changes=[Change(column="lowest_spo2_pct", from_day=1, to_day=2, direction="rise", at_least=3)],
                measures=[M(kind="count_patients", label="patients"), M(kind="percent_patients", conditions=DEATH, label="mortality_rate")])
    hinted, sql, pandas_ = through_the_whole_route(spec, question, frame, key_count=1)
    assert hinted.compare_to_rest is False
    people = per_patient(frame)
    met = moved(frame, "lowest_spo2_pct", 1, 2, "rise", 3).reindex(people.index)
    chosen = people[(people.stay >= 2) & met]
    truth = {(sex,): (float(len(g)), round(mortality(g), 4)) for sex, g in chosen.groupby("sex")}
    assert truth and sql == pandas_ == truth


def test_two_changes_must_both_hold_for_the_met_group(frame):
    question = ("Among patients who stayed in the ICU for at least three days, identify those whose highest heart rate increased by at "
                "least 5 bpm and whose lowest SpO2 increased by at least 2 percentage points between ICU day 1 and day 3. Compare these "
                "patients against patients who did not meet both criteria. For each group, calculate the in-hospital mortality rate "
                "and the average ICU length of stay.")
    spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">=", value="3")], compare_to_rest=True,
                changes=[Change(column="highest_heart_rate_bpm", from_day=1, to_day=3, direction="rise", at_least=5),
                         Change(column="lowest_spo2_pct", from_day=1, to_day=3, direction="rise", at_least=2)],
                measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_stay")])
    hinted, sql, pandas_ = through_the_whole_route(spec, question, frame, key_count=1)
    assert (hinted.met_label, hinted.rest_label) == ("Met both", "Did not meet both")
    people = per_patient(frame)
    met = (moved(frame, "highest_heart_rate_bpm", 1, 3, "rise", 5) & moved(frame, "lowest_spo2_pct", 1, 3, "rise", 2)).reindex(people.index)
    truth = {}
    for who, mask in (("Met both", met), ("Did not meet both", ~met)):
        group = people[(people.stay >= 3) & mask]
        if len(group):
            truth[(who,)] = (round(mortality(group), 4), round(mean_stay(group), 4), float(len(group)))
    assert sql == pandas_ == truth


# --- unseen runs of days -------------------------------------------------------------------------------------------------

def test_two_consecutive_low_spo2_days_by_sex(frame):
    question = ("Identify patients who had at least two consecutive ICU days with a lowest SpO2 below 92. By sex, calculate the "
                "number of patients and the in-hospital mortality rate.")
    spec = Spec(group_by=["sex"], consecutive=Consecutive(conditions=[C(column="lowest_spo2_pct", op="<", value="92")], min_days=2),
                measures=[M(kind="count_patients", label="patients"), M(kind="percent_patients", conditions=DEATH, label="mortality_rate")])
    hinted, sql, pandas_ = through_the_whole_route(spec, question, frame, key_count=1)
    people = per_patient(frame)
    chosen = people.loc[sorted(runs_at_least(frame, frame.lowest_spo2_pct < 92, 2))]
    truth = {(sex,): (float(len(g)), round(mortality(g), 4)) for sex, g in chosen.groupby("sex")}
    assert truth and sql == pandas_ == truth


def test_three_consecutive_ventilated_days_with_a_low_pressure_and_a_minimum_group_size(frame):
    question = ("Identify patients with at least three consecutive ICU days on which they were mechanically ventilated and their "
                "lowest mean arterial pressure was below 75 mmHg. Group patients by sex and calculate the number of patients and the "
                "in-hospital mortality rate. Only include groups with at least three patients.")
    spec = Spec(group_by=["sex"], min_patients=3,
                consecutive=Consecutive(conditions=[C(column="mechanical_ventilation", op="=", value="1"),
                                                    C(column="lowest_map_mmhg", op="<", value="75")], min_days=3),
                measures=[M(kind="count_patients", label="patients"), M(kind="percent_patients", conditions=DEATH, label="mortality_rate")])
    hinted, sql, pandas_ = through_the_whole_route(spec, question, frame, key_count=1)
    mask = (frame.mechanical_ventilation == 1) & (frame.lowest_map_mmhg < 75)
    chosen = per_patient(frame).loc[sorted(runs_at_least(frame, mask, 3))]
    truth = {(sex,): (float(len(g)), round(mortality(g), 4)) for sex, g in chosen.groupby("sex") if len(g) >= 3}
    assert truth and sql == pandas_ == truth


# --- an unseen count of criteria -----------------------------------------------------------------------------------------

Q_CRITERIA = ("Among patients with an admission SOFA score of at least 4, identify whether each patient experienced any of the following "
              "during their first two ICU days:\n"
              "- Highest heart rate above 100 bpm.\n"
              "- Lowest GCS below 9.\n"
              "- Highest respiratory rate above 22 breaths per minute.\n"
              "Group patients by the number of distinct findings they had, from zero to three. For each group, calculate the patient "
              "count, mortality rate and average ICU length of stay.")


def test_a_count_of_criteria_with_other_columns_and_a_two_day_window(frame):
    spec = Spec(cohort=[C(column="admission_sofa_score", op=">=", value="4")],
                measures=[M(kind="count_patients", label="patient_count"), M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_icu_stay")])
    hinted, sql, pandas_ = through_the_whole_route(spec, Q_CRITERIA, frame, key_count=1)
    assert [(x.column, x.op, x.value) for x in hinted.criteria] == [
        ("highest_heart_rate_bpm", ">", "100"), ("lowest_gcs", "<", "9"), ("highest_resp_rate_per_min", ">", "22")]
    assert hinted.criteria_first_days == 2
    early = frame[frame.icu_day <= 2].groupby("patient_id").agg(hr=("highest_heart_rate_bpm", "max"), gcs=("lowest_gcs", "min"),
                                                                rr=("highest_resp_rate_per_min", "max"))
    people = per_patient(frame)
    count = ((early.hr > 100).astype(int) + (early.gcs < 9).astype(int) + (early.rr > 22).astype(int)).reindex(people.index).fillna(0)
    chosen = people[people.sofa >= 4]
    truth = {(str(int(k)),): (float(len(g)), round(mortality(g), 4), round(mean_stay(g), 4)) for k, g in chosen.groupby(count[chosen.index])}
    assert len(truth) >= 2 and sql == pandas_ == truth


def test_a_form_that_counts_criteria_for_an_ordinary_question_has_them_cleared_and_still_answers(frame):
    question = "How many patients had a highest lactate above 4 at some point?"
    spec = Spec(cohort=[C(column="highest_lactate_mmol_l", op=">", value="4")], criteria=[
        C(column="highest_lactate_mmol_l", op=">", value="4"), C(column="highest_creatinine_mg_dl", op=">", value="2")],
        criteria_first_days=3, measures=[M(kind="count_patients", label="patients")])
    hinted = apply_question_hints(spec, question, frame)
    assert hinted.criteria == [] and hinted.criteria_first_days is None
    out = result_rows(compile_spec(hinted, frame).sql)
    assert int(out.iloc[0, 0]) == frame[frame.highest_lactate_mmol_l > 4].patient_id.nunique()


# --- an unseen share of a subset -----------------------------------------------------------------------------------------

def test_the_share_of_deaths_by_admission_source_among_patients_who_ever_had_vasopressors(frame):
    question = ("Among patients who received vasopressors at least once during their ICU stay, what share of the deaths came from each "
                "admission source?")
    spec = Spec(group_by=["icu_admission_source"], measures=[M(kind="share_of_subset", conditions=DEATH, label="share_pct")])
    hinted, sql, pandas_ = through_the_whole_route(spec, question, frame, key_count=1)
    ever = frame[frame.vasopressor_use == 1].patient_id.unique()
    people = per_patient(frame)
    dead = people[people.index.isin(ever) & (people.death == 1)]
    counts = dead.groupby("source").size()
    truth = {(src,): round(100.0 * n / counts.sum(), 4) for src, n in counts.items()}
    first = lambda t: {k: float(v[0]) for k, v in t.items()}  # noqa: E731  (the SQL also returns a trailing patient count)
    assert first(sql) == first(pandas_) == truth and abs(sum(truth.values()) - 100.0) < 1e-6


# --- near misses: wording that must NOT trigger an override --------------------------------------------------------------

def test_a_day_number_without_change_wording_is_not_a_change(frame):
    question = "What is the average highest lactate on ICU day 3 for patients who survived?"
    spec = Spec(changes=[Change(column="highest_lactate_mmol_l", from_day=1, to_day=3, direction="rise", at_least=1)], compare_to_rest=True,
                measures=[M(kind="mean_patient", column="admission_sofa_score", label="avg")])
    hinted = apply_question_hints(spec, question, frame)
    assert hinted.changes == [] and hinted.compare_to_rest is False


def test_a_not_survive_question_is_not_a_comparison_with_those_who_did_not_meet(frame):
    question = "What is the average age of patients who did not survive?"
    spec = Spec(compare_to_rest=True, measures=[M(kind="mean_patient", column="age_years", label="avg_age")],
                cohort=[C(column="in_hospital_death", op="=", value="1")])
    hinted = apply_question_hints(spec, question, frame)
    assert hinted.compare_to_rest is False and not hinted.changes


def test_a_rate_per_group_is_not_a_share_of_a_subset():
    question = "What is the rate of mechanical ventilation among patients older than 65 per sex?"
    assert not form_handles_wording(question)
    assert model_gave_up(Spec(fits=False), question)
    assert not form_handles_wording("What percentage of ventilated patients who died were in each hospital unit?")
    assert form_handles_wording("What percentage of surviving patients were discharged to each discharge location?")


def test_how_many_patients_had_more_than_two_abnormal_labs_is_not_a_criteria_count(frame):
    question = "How many patients had more than two abnormal labs?"
    assert "criteria" not in cue_groups(question)
    spec = Spec(criteria=[C(column="highest_lactate_mmol_l", op=">", value="2")], criteria_first_days=2,
                measures=[M(kind="count_patients", label="patients")], cohort=[C(column="admission_sofa_score", op=">", value="2")])
    assert apply_question_hints(spec, question, frame).criteria == []


def test_consecutive_in_a_sense_the_form_has_no_field_for_is_refused_before_a_model_call():
    assert unsupported_question("How many patients had consecutive admissions to the ICU?")
    assert unsupported_question("What is the longest consecutive period of fever per patient?")
    assert not unsupported_question("Identify patients with at least two consecutive ICU days with a lowest SpO2 below 92.")


def test_a_change_the_words_do_not_let_the_rules_read_is_refused_not_dropped(frame):
    question = ("Among patients whose highest heart rate shot up by 20 from ICU day 2 to day 4, calculate the in-hospital mortality "
                "rate and the average ICU length of stay.")
    spec = Spec(changes=[Change(column="highest_heart_rate_bpm", from_day=2, to_day=4, direction="rise", at_least=20)],
                measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate")])
    with pytest.raises(DoesNotFit):
        apply_question_hints(spec, question, frame)


def test_the_rest_of_the_stay_is_not_a_comparison_group(frame):
    question = ("Among patients whose highest heart rate rose by at least 5 between ICU day 2 and day 4, calculate the mortality rate "
                "over the rest of the stay.")
    spec = Spec(changes=[Change(column="highest_heart_rate_bpm", from_day=2, to_day=4, direction="rise", at_least=5)], compare_to_rest=True,
                measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate")])
    assert apply_question_hints(spec, question, frame).compare_to_rest is False


def test_a_listed_measure_with_a_qualifier_is_kept_as_the_model_wrote_it(frame):
    base = ("Among patients who stayed in the ICU for at least four days, identify those whose highest heart rate increased by at least 5 "
            "between ICU day 2 and day 4. Compare these patients against patients who did not meet this criterion. For each group, "
            "calculate the in-hospital mortality rate and ")
    modelled = [M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                M(kind="mean_patient", column="icu_length_of_stay_days", label="my_own_label")]

    def labels(tail):
        spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">=", value="4")], measures=modelled,
                    changes=[Change(column="highest_heart_rate_bpm", from_day=2, to_day=4, direction="rise", at_least=5)], compare_to_rest=True)
        return [m.label for m in apply_question_hints(spec, base + tail, frame).measures]

    assert labels("the average ICU length of stay.") == ["mortality_rate", "avg_icu_length_of_stay"]  # nothing qualifies it: rebuilt
    assert labels("the average ICU length of stay among survivors.") == ["mortality_rate", "my_own_label"]  # a qualifier: left alone
    assert labels("the average ICU length of stay within the first three days.") == ["mortality_rate", "my_own_label"]


def test_a_percent_with_a_window_is_not_rebuilt_as_an_ever_flag(frame):
    base = ("Among patients who stayed in the ICU for at least four days, identify those whose highest heart rate increased by at least 5 "
            "between ICU day 2 and day 4. Compare these patients against patients who did not meet this criterion. For each group, "
            "calculate the in-hospital mortality rate and the percentage of patients who required mechanical ventilation ")
    modelled = [M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                M(kind="percent_patients", conditions=[C(column="mechanical_ventilation", op="=", value="1")], first_days=3, label="vent_first_3")]

    def labels(tail):
        spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">=", value="4")], measures=modelled,
                    changes=[Change(column="highest_heart_rate_bpm", from_day=2, to_day=4, direction="rise", at_least=5)], compare_to_rest=True)
        return [(m.label, m.first_days) for m in apply_question_hints(spec, base + tail, frame).measures]

    assert labels("during the first three ICU days.") == [("mortality_rate", None), ("vent_first_3", 3)]  # kept: the window is the model's
    assert labels("at any point during their stay.")[1] == ("pct_mechanical_ventilation", None)  # the whole stay: rebuilt, no window


def test_their_lowest_is_tied_to_the_column_whose_words_follow_it(frame):
    heart = Spec(measures=[M(kind="mean_daily", column="highest_heart_rate_bpm", label="avg_hr")])
    untied = "What is the average heart rate of patients with their highest lactate above 4?"
    assert _extremes_from_wording(heart, untied, frame).measures[0].kind == "mean_daily"
    pressure = Spec(measures=[M(kind="mean_daily", column="lowest_map_mmhg", label="avg_map")])
    tied = "What is the mean of their lowest mean arterial pressure by sex?"
    assert _extremes_from_wording(pressure, tied, frame).measures[0].kind == "mean_of_patient_min"


def test_a_share_about_patients_who_did_not_survive_is_refused_not_turned_into_survivors(frame):
    question = "Among patients who received vasopressors at least once, what percentage of patients who did not survive were discharged to each location?"
    spec = Spec(group_by=["icu_discharge_location"], measures=[M(kind="share_of_subset", conditions=DEATH, label="share_pct")])
    with pytest.raises(DoesNotFit):
        apply_question_hints(spec, question, frame)


# --- the overrides say so, and are silent when the model already agrees --------------------------------------------------

def test_every_override_is_logged_with_what_the_model_wrote_and_the_rule_that_changed_it(frame, caplog):
    spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">", value="4")], group_by=["sex"],
                changes=[Change(column="highest_heart_rate_bpm", from_day=2, to_day=4, direction="rise", at_least=5)], compare_to_rest=True,
                met_label="in_hospital_death", rest_label="in_hospital_death",
                measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate")])
    with caplog.at_level(logging.INFO, logger="forge.sql_agent"):
        apply_question_hints(spec, Q_HEART_RATE, frame)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("HINT | override ")]
    assert any(l.startswith("HINT | override cohort: model=") and "wording=operator-words" in l for l in lines), lines
    assert any("override met_label: model='in_hospital_death'" in l for l in lines), lines
    assert all(" wording=" in l and " model=" in l for l in lines)
    assert not any("sex" in l and "override group_by" in l for l in lines)  # the model's grouping was right: no line


def test_a_form_that_already_agrees_with_the_wording_is_left_alone_and_silent(frame, caplog):
    question = "By sex, how many patients aged 65 or older are there, and what is the mortality rate?"
    spec = Spec(cohort=[C(column="age_years", op=">=", value="65")], group_by=["sex"],
                measures=[M(kind="count_patients", label="patients"), M(kind="percent_patients", conditions=DEATH, label="mortality_rate")])
    with caplog.at_level(logging.INFO, logger="forge.sql_agent"):
        hinted = apply_question_hints(spec, question, frame)
    assert not [r for r in caplog.records if r.getMessage().startswith("HINT | override")]
    assert hinted == spec


# --- the schema the model is shown holds only what its question can use ---------------------------------------------------

def _properties(model):
    return set(model.model_json_schema()["properties"])


def test_an_ordinary_question_is_offered_none_of_the_shape_fields(frame):
    plain = "What is the average ICU length of stay by sex among patients aged 65 or older?"
    assert cue_groups(plain) == frozenset()
    names = _properties(spec_model_for(frame.columns, plain))
    assert not names & {"changes", "compare_to_rest", "met_label", "rest_label", "group_by_bands", "consecutive", "recovery",
                        "criteria", "criteria_first_days", "criteria_label"}
    kinds = spec_model_for(frame.columns, plain).model_json_schema()["$defs"]["Measure"]["properties"]["kind"]["enum"]
    assert "share_of_subset" not in kinds and "recovery_rate" not in kinds and "criteria_coverage" not in kinds
    assert {"percent_patients", "mean_patient", "count_patients"} <= set(kinds)


@pytest.mark.parametrize("question,group,field", [
    (Q_HEART_RATE, "changes", "changes"), (Q_RESP_BANDS, "bands", "group_by_bands"), (Q_CRITERIA, "criteria", "criteria"),
    ("Identify patients with at least two consecutive ICU days with a lowest SpO2 below 92.", "run", "consecutive"),
    ("Among patients who recovered, what is the mortality?", "run", "recovery"),
])
def test_a_question_with_the_wording_is_offered_the_fields_that_wording_reads(frame, question, group, field):
    assert group in cue_groups(question)
    assert field in _properties(spec_model_for(frame.columns, question))


def test_the_full_form_is_still_the_default_and_a_trimmed_form_still_reads_every_field(frame):
    assert "changes" in _properties(spec_model_for(frame.columns))  # no question: everything
    trimmed = spec_model_for(frame.columns, "What is the average age by sex?")
    read = trimmed.model_validate({"changes": [{"column": "lowest_map_mmhg", "from_day": 1, "to_day": 3, "direction": "fall", "at_least": 10}]})
    assert read.changes and isinstance(read, Spec)  # what the schema left out is still accepted, so a stray reply does not fail


def test_trimming_can_be_switched_off(frame, monkeypatch):
    monkeypatch.setenv("SECUREQUERY_SPEC_TRIM", "off")
    assert cue_groups("What is the average age by sex?") == cue_groups(None)
    assert "changes" in _properties(spec_model_for(frame.columns, "What is the average age by sex?"))


def test_the_column_pinning_and_the_trimming_work_together(frame):
    with use_spec_columns(frame.columns, "What is the average age by sex?"):
        model = spec_schema()
    schema = model.model_json_schema()
    assert "changes" not in schema["properties"]
    assert "enum" in schema["$defs"]["Column"] and "icu_discharge_location" in schema["$defs"]["Column"]["enum"]


def test_the_prompt_leaves_out_the_rules_a_question_cannot_use(frame):
    full, plain = spec_prompt(frame), spec_prompt(frame, "What is the average age by sex?")
    assert "- consecutive:" in full and "- criteria:" in full and "- changes:" in full and "- share_of_subset:" in full
    assert not any(f"- {name}:" in plain for name in ("consecutive", "criteria", "changes", "share_of_subset"))
    assert "- cohort:" in plain and "- measures, in the order asked" in plain
    assert "- changes:" in spec_prompt(frame, Q_HEART_RATE)


def test_the_form_a_question_gets_is_smaller_and_the_checker_and_writer_get_the_same_one(frame):
    tiktoken = pytest.importorskip("tiktoken")
    import json

    encoder = tiktoken.get_encoding("o200k_base")

    def tokens(question):
        schema = json.dumps(spec_model_for(frame.columns, question).model_json_schema(), separators=(",", ":"))
        return len(encoder.encode(schema)) + len(encoder.encode(spec_prompt(frame, question)))

    full, plain = tokens(None), tokens("What is the average ICU length of stay by sex?")
    assert plain < 0.7 * full
    assert tokens(Q_HEART_RATE) < full and tokens(Q_CRITERIA) < full
    assert json.dumps(spec_model_for(frame.columns, Q_HEART_RATE).model_json_schema()) == \
        json.dumps(spec_model_for(frame.columns, Q_HEART_RATE).model_json_schema())


# --- column names -------------------------------------------------------------------------------------------------------

def test_a_measure_labelled_with_a_data_column_name_gets_a_clean_name_not_a_numbered_one(frame):
    spec = Spec(group_by=["sex"], measures=[M(kind="percent_patients", conditions=DEATH, label="in_hospital_death"),
                                            M(kind="count_patients", label="patients")])
    columns = compile_spec(spec, frame).columns
    assert "in_hospital_death_2" not in columns and "percent_in_hospital_death" in columns


def test_the_share_column_is_named_for_what_it_is(frame):
    generic = Spec(group_by=["icu_discharge_location"],
                   measures=[M(kind="share_of_subset", conditions=[C(column="in_hospital_death", op="=", value="0")],
                               label="percentage_patients_with_conditions")])
    assert "share_of_survivors_pct" in compile_spec(generic, frame).columns
    other = Spec(group_by=["icu_discharge_location"],
                 measures=[M(kind="share_of_subset", conditions=DEATH, label="percentage_patients_with_conditions")])
    assert "icu_discharge_location_share_pct" in compile_spec(other, frame).columns
    kept = Spec(group_by=["icu_discharge_location"], measures=[M(kind="share_of_subset", conditions=DEATH, label="share_pct")])
    assert "share_pct" in compile_spec(kept, frame).columns  # a model's own sensible name is kept
