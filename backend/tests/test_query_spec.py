"""The spec compiler against the golden corpus: a hand-written spec per question must compile to SQL whose result equals
the independent pandas calculation. No model is involved, so this proves the compiler on its own."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend.tests import test_golden_queries as golden  # noqa: E402
from llm_checker.agent import analytical_problem  # noqa: E402
from question.query_spec import Bands, Change, Condition as C, Consecutive, DoesNotFit, Measure as M, Spec, compile_spec  # noqa: E402
from sql_agent.tools.database import read_data  # noqa: E402
from sql_agent.tools.execution import run_sql  # noqa: E402
from sql_agent.validator import validate_sql  # noqa: E402

DEATH = [C(column="in_hospital_death", op="=", value="1")]


def pct(label, conditions, first_days=None):
    return M(kind="percent_patients", conditions=conditions, first_days=first_days, label=label)


def mean(label, column):
    return M(kind="mean_patient", column=column, label=label)


SPECS: dict[str, Spec] = {
    "c01_any_point_vent_by_dx": Spec(
        fits=True, group_by=["primary_diagnosis_category"],
        cohort=[C(column="age_years", op=">=", value="65"), C(column="admission_sofa_score", op=">=", value="6"),
                C(column="mechanical_ventilation", op="=", value="1")],
        measures=[pct("mortality_rate", DEATH), mean("mean_icu_los", "icu_length_of_stay_days"),
                  mean("mean_charlson", "charlson_comorbidity_index")]),
    "c02_same_day_vent_vaso_first3_by_sex": Spec(
        fits=True, group_by=["sex"], cohort_first_days=3,
        cohort=[C(column="mechanical_ventilation", op="=", value="1"), C(column="vasopressor_use", op="=", value="1")],
        measures=[pct("mortality_rate", DEATH), mean("mean_icu_los", "icu_length_of_stay_days"),
                  M(kind="count_patients", label="patients")]),
    "c03_pct_low_pf_any_point_by_source": Spec(
        fits=True, group_by=["icu_admission_source"], cohort=[C(column="age_years", op=">=", value="50")],
        measures=[pct("pct_low_pf", [C(column="lowest_pao2_fio2_ratio", op="<", value="200")])]),
    "c05_median_los_by_dx_high_charlson": Spec(
        fits=True, group_by=["primary_diagnosis_category"],
        cohort=[C(column="charlson_comorbidity_index", op=">=", value="3")],
        measures=[M(kind="median_patient", column="icu_length_of_stay_days", label="median_los"),
                  M(kind="count_patients", label="patients")]),
    "c06_top3_dx_mortality_ventilated": Spec(
        fits=True, group_by=["primary_diagnosis_category"], cohort=[C(column="mechanical_ventilation", op="=", value="1")],
        measures=[pct("mortality_rate", DEATH)], order="desc", limit=3),
    "c08_single_pct_died_sofa8": Spec(
        fits=True, cohort=[C(column="admission_sofa_score", op=">=", value="8")], measures=[pct("pct_died", DEATH)]),
    "c09_count_patients_low_gcs_and_vaso_same_day": Spec(
        fits=True, cohort=[C(column="lowest_gcs", op="<=", value="10"), C(column="vasopressor_use", op="=", value="1")],
        measures=[M(kind="count_patients", label="patients")]),
    "c10_ever_high_lactate_by_sex": Spec(
        fits=True, group_by=["sex"], cohort=[C(column="highest_lactate_mmol_l", op=">", value="2")],
        measures=[mean("mean_age", "age_years"), mean("mean_charlson", "charlson_comorbidity_index"),
                  pct("mortality_rate", DEATH)]),
    "c12_peak_lactate_first3_and_mortality_by_dx": Spec(
        fits=True, group_by=["primary_diagnosis_category"],
        measures=[M(kind="mean_of_patient_max", column="highest_lactate_mmol_l", first_days=3, label="mean_peak_lactate"),
                  pct("mortality_rate", DEATH)]),
    "c13_two_level_same_day_pf_vent_first5": Spec(
        fits=True, group_by=["sex", "icu_admission_source"],
        measures=[pct("pct_low_pf_ventilated", [C(column="lowest_pao2_fio2_ratio", op="<", value="250"),
                                                   C(column="mechanical_ventilation", op="=", value="1")], first_days=5),
                  M(kind="count_patients", label="patients")]),
    "c14_pct_high_charlson_and_mean_age_by_dx": Spec(
        fits=True, group_by=["primary_diagnosis_category"],
        measures=[pct("pct_high_charlson", [C(column="charlson_comorbidity_index", op=">=", value="3")]),
                  mean("mean_age", "age_years")]),
    "c15_mean_min_spo2_long_stay_by_source": Spec(
        fits=True, group_by=["icu_admission_source"], cohort=[C(column="icu_length_of_stay_days", op=">", value="3")],
        measures=[M(kind="mean_of_patient_min", column="lowest_spo2_pct", label="mean_lowest_spo2"), pct("mortality_rate", DEATH)]),
}
CASES = {case.id: case for case in golden.CASES}


@pytest.fixture(scope="module")
def frame():
    return read_data()


def _rows(result: dict, drop_extra_count: bool, width: int) -> list[tuple]:
    columns = result["columns"]
    keep = [i for i, name in enumerate(columns) if not (drop_extra_count and name in {"patient_count", "n_patients"})]
    rows = [tuple(row[columns[i]] for i in keep) for row in result["rows"]]
    assert len(keep) == width, (columns, width)
    return rows


def _close(a, b) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-6)


@pytest.mark.parametrize("case_id", list(SPECS))
def test_compiled_spec_matches_pandas(case_id, frame):
    case = CASES[case_id]
    compiled = compile_spec(SPECS[case_id], frame)
    assert validate_sql(compiled.sql)["valid"], compiled.sql
    result = run_sql(compiled.sql)
    assert result["status"] == "success", (result, compiled.sql)
    expected = case.expected(frame)
    want = [tuple(r) for r in expected.itertuples(index=False, name=None)]
    got = _rows(result, compiled.n_column is not None and expected.shape[1] < len(result["columns"]), expected.shape[1])
    ordered = "ORDER BY" in case.sql.upper() and SPECS[case_id].order is not None
    if not ordered:
        key = lambda r: tuple(str(v) for v in r[: len(SPECS[case_id].group_by)])
        got, want = sorted(got, key=key), sorted(want, key=key)
    assert len(got) == len(want), (got, want, compiled.sql)
    for g, w in zip(got, want):
        assert all(_close(a, b) for a, b in zip(g, w)), (g, w, compiled.sql)


@pytest.mark.parametrize("case_id", list(SPECS))
def test_compiled_sql_is_not_flagged_by_the_grain_guard(case_id, frame):
    compiled = compile_spec(SPECS[case_id], frame)
    assert analytical_problem(CASES[case_id].question, compiled.sql) is None, compiled.sql


def test_questions_outside_the_form_are_refused():
    frame = read_data()
    for bad in (
        Spec(fits=False, measures=[]),
        Spec(fits=True, measures=[]),
        # a daily column cannot be a patient maximum
        Spec(fits=True, measures=[M(kind="max_patient", column="highest_lactate_mmol_l")]),
        # a patient column cannot be a daily extreme
        Spec(fits=True, measures=[M(kind="mean_of_patient_max", column="age_years")]),
        # a daily measurement (not the day number) cannot be a group
        Spec(fits=True, group_by=["highest_lactate_mmol_l"], measures=[M(kind="count_patients")]),
        # invented column, wrong label, non-numeric value for a number
        Spec(fits=True, measures=[mean("m", "no_such_column")]),
        Spec(fits=True, cohort=[C(column="sex", op="=", value="Martian")], measures=[M(kind="count_patients")]),
        Spec(fits=True, cohort=[C(column="age_years", op=">=", value="old")], measures=[M(kind="count_patients")]),
    ):
        with pytest.raises(DoesNotFit):
            compile_spec(bad, frame)


def test_category_values_are_quoted_and_matched_case_insensitively():
    frame = read_data()
    label = str(frame["sex"].dropna().iloc[0])
    compiled = compile_spec(Spec(fits=True, cohort=[C(column="SEX", op="=", value=label.lower())],
                                  measures=[M(kind="count_patients", label="n")]), frame)
    assert f"'{label}'" in compiled.sql
    assert run_sql(compiled.sql)["status"] == "success"


def test_output_fields_describe_the_answer():
    frame = read_data()
    compiled = compile_spec(SPECS["c02_same_day_vent_vaso_first3_by_sex"], frame)
    assert compiled.key_columns == ["sex"] and compiled.n_column is None and compiled.counted_by == "value"
    grouped = compile_spec(SPECS["c14_pct_high_charlson_and_mean_age_by_dx"], frame)
    assert grouped.n_column == "patient_count"
    single = compile_spec(SPECS["c08_single_pct_died_sofa8"], frame)
    assert single.counted_by == "percent" and single.denominator == "patients" and single.key_columns == []


def test_a_sloppy_form_is_repaired_from_the_data():
    """What the local model actually wrote for the ventilation question: yes/no words, the day column in the cohort,
    a mean of the 0/1 death flag and stray conditions on mean measures."""
    frame = read_data()
    spec = Spec(
        fits=False, group_by=["primary_diagnosis_category"], order="asc",
        cohort=[C(column="age_years", op=">=", value="65"), C(column="admission_sofa_score", op=">=", value="8"),
                C(column="mechanical_ventilation", op="=", value="yes"), C(column="vasopressor_use", op="=", value="yes"),
                C(column="icu_day", op="<=", value="3")],
        cohort_first_days=3,
        measures=[M(kind="mean_patient", column="in_hospital_death", conditions=DEATH, label="in-hospital mortality rate"),
                  M(kind="mean_patient", column="icu_length_of_stay_days",
                    conditions=[C(column="icu_length_of_stay_days", op="=", value="average")], label="average ICU length of stay"),
                  M(kind="mean_patient", column="charlson_comorbidity_index", label="average Charlson Comorbidity Index"),
                  pct("severe", [C(column="lowest_pao2_fio2_ratio", op="<", value="100")])])
    from question.query_spec import apply_question_hints

    compiled = compile_spec(apply_question_hints(spec, "Compare outcomes by diagnosis category"), frame)
    assert "ORDER BY" in compiled.sql and "DESC" not in compiled.sql and "ASC" not in compiled.sql.split("ORDER BY")[1].split("\n")[0].upper().replace("PRIMARY_DIAGNOSIS_CATEGORY", "")
    assert "icu_day <= 3" in compiled.sql and compiled.sql.count("icu_day <= 3") == 1
    assert "100.0 * AVG(f0)" in compiled.sql  # the death mean became a percent
    result = run_sql(compiled.sql)
    assert result["status"] == "success", (result, compiled.sql)
    # the same answer as a spec written correctly
    right = Spec(
        fits=True, group_by=["primary_diagnosis_category"], cohort_first_days=3,
        cohort=[C(column="age_years", op=">=", value="65"), C(column="admission_sofa_score", op=">=", value="8"),
                C(column="mechanical_ventilation", op="=", value="1"), C(column="vasopressor_use", op="=", value="1")],
        measures=[pct("a", DEATH), mean("b", "icu_length_of_stay_days"), mean("c", "charlson_comorbidity_index"),
                  pct("d", [C(column="lowest_pao2_fio2_ratio", op="<", value="100")])])
    other = run_sql(compile_spec(right, frame).sql)
    key = lambda r: str(r["primary_diagnosis_category"])
    assert [tuple(r.values())[1:5] for r in sorted(result["rows"], key=key)] == [tuple(r.values())[1:5] for r in sorted(other["rows"], key=key)]


def test_unsupported_questions_are_recognised_from_the_wording():
    from question.query_spec import unsupported_question

    for text in ("What is the ratio of vasopressor patients to ventilated patients?", "Show the trend of lactate by ICU day",
                 "How many ventilated patient-days were there?", "Is age correlated with BMI?"):
        assert unsupported_question(text), text
    assert not unsupported_question("Compare mortality and mean stay by diagnosis category among patients aged 65 or older")


def test_a_very_long_label_does_not_become_the_column_name():
    frame = read_data()
    compiled = compile_spec(Spec(fits=True, measures=[pct("percentage of patients who experienced severe oxygenation "
                                                         "impairment at any point during their ICU stay",
                                                         [C(column="lowest_pao2_fio2_ratio", op="<", value="100")])]), frame)
    assert "AS percent_lowest_pao2_fio2_ratio_below_100" in compiled.sql


def test_the_prompt_lists_documented_labels_but_no_values_from_the_rows():
    from question.query_spec import spec_prompt

    frame = read_data()
    prompt = spec_prompt(frame)
    assert "primary_diagnosis_category [" in prompt and "Respiratory failure" in prompt  # from the dictionary
    # an identifier-like column's real values are never put in the prompt
    for value in frame["patient_id"].astype(str).unique()[:5]:
        assert value not in prompt
    for column in ("icu_admit_date", "calendar_date"):
        assert str(frame[column].dropna().iloc[0]) not in prompt


def _pandas_change(frame, column="highest_creatinine_mg_dl"):
    """Per patient: last recorded value minus first recorded value, by day."""
    recorded = frame.dropna(subset=[column]).sort_values(["patient_id", "icu_day"])
    grouped = recorded.groupby("patient_id")[column]
    return (grouped.last() - grouped.first())


def test_minimum_patients_and_change_over_the_stay_match_pandas(frame):
    spec = Spec(
        fits=True, group_by=["primary_diagnosis_category"], min_patients=5, order="desc",
        cohort=[C(column="age_years", op=">=", value="50")],
        measures=[pct("mortality_rate", DEATH),
                  M(kind="mean_change", column="highest_creatinine_mg_dl", label="mean_creatinine_change")])
    compiled = compile_spec(spec, frame)
    assert "HAVING COUNT(*) >= 5" in compiled.sql and "ORDER BY mortality_rate DESC" in compiled.sql
    assert any("last recorded value minus the first" in text for text in compiled.assumptions)
    assert any("fewer than 5 patients" in text for text in compiled.assumptions)
    result = run_sql(compiled.sql)
    assert result["status"] == "success", (result, compiled.sql)

    patients = frame.drop_duplicates("patient_id").set_index("patient_id")
    patients = patients[patients.age_years >= 50]
    patients["change"] = _pandas_change(frame).reindex(patients.index)
    groups = patients.groupby("primary_diagnosis_category")
    expected = pd.DataFrame({
        "mortality_rate": 100 * groups.in_hospital_death.mean(),
        "mean_creatinine_change": groups.change.mean(), "n": groups.size()})
    expected = expected[expected.n >= 5].sort_values("mortality_rate", ascending=False)
    assert len(expected) > 0, "choose a cohort with groups of at least five"
    got = [(row["primary_diagnosis_category"], row["mortality_rate"], row["mean_creatinine_change"]) for row in result["rows"]]
    want = [(name, row.mortality_rate, row.mean_creatinine_change) for name, row in expected.iterrows()]
    assert [g[0] for g in got] == [w[0] for w in want]  # same groups, same rank order
    assert all(_close(g[1], w[1]) and _close(g[2], w[2]) for g, w in zip(got, want))


def test_a_minimum_that_no_group_reaches_gives_an_empty_table_not_an_error(frame):
    spec = Spec(fits=True, group_by=["primary_diagnosis_category"], min_patients=500,
                measures=[pct("mortality_rate", DEATH)])
    result = run_sql(compile_spec(spec, frame).sql)
    assert result["status"] == "success" and result["row_count"] == 0


def test_change_needs_a_daily_column_and_a_sort_only_when_asked_for(frame):
    from question.query_spec import apply_question_hints

    with pytest.raises(DoesNotFit):
        compile_spec(Spec(fits=True, measures=[M(kind="mean_change", column="age_years")]), frame)
    asked = Spec(fits=True, measures=[M(kind="count_patients")], order="desc")
    assert apply_question_hints(asked, "How many patients, ranked by group size?").order == "desc"
    assert apply_question_hints(asked, "How many patients are there?").order is None


def test_dropping_the_minimum_size_rule_keeps_the_rest_of_the_question():
    from question.relax import drop_minimum_size_rule

    question = ("Compare mortality by diagnosis category. Only include categories with at least five qualifying "
                "patients, and rank them by mortality rate in descending order.")
    relaxed, clause = drop_minimum_size_rule(question)
    assert clause == "Only include categories with at least five qualifying patients"
    assert relaxed == "Compare mortality by diagnosis category. Rank them by mortality rate in descending order."
    assert drop_minimum_size_rule("Compare mortality by group, only including groups with at least 10 patients.")[0] == "Compare mortality by group."
    for untouched in ("Average age by sex", "How many patients had at least 5 days in the ICU?", "Which sex has more than 3 diagnoses?"):
        assert drop_minimum_size_rule(untouched) is None


# --- the pandas executor must agree with the SQL compiler on every golden spec -------------------------------------


@pytest.mark.parametrize("case_id", list(SPECS))
def test_pandas_executor_matches_the_sql_compiler(case_id, frame):
    from question.query_spec_pandas import run_spec_pandas

    spec = SPECS[case_id]
    compiled = compile_spec(spec, frame)
    sql_rows = run_sql(compiled.sql)["rows"]
    table = run_spec_pandas(spec, frame)
    assert list(table.columns) == compiled.columns
    assert len(table) == len(sql_rows), (table, sql_rows)
    key = lambda r: tuple(str(r[c]) for c in compiled.key_columns)
    got = sorted(table.to_dict("records"), key=key)
    want = sorted(sql_rows, key=key)
    for g, w in zip(got, want):
        for name in compiled.columns:
            if isinstance(w[name], str) or isinstance(g[name], str):
                assert g[name] == w[name]
            else:
                assert (g[name] is None or pd.isna(g[name])) == (w[name] is None) or _close(g[name], w[name]), (name, g, w)
                if w[name] is not None and not pd.isna(g[name]):
                    assert _close(g[name], w[name]), (name, g[name], w[name])


def test_pandas_executor_matches_for_minimum_size_change_and_order(frame):
    from question.query_spec_pandas import run_spec_pandas

    spec = Spec(
        fits=True, group_by=["primary_diagnosis_category"], min_patients=5, order="desc",
        cohort=[C(column="age_years", op=">=", value="50")],
        measures=[pct("mortality_rate", DEATH), M(kind="mean_change", column="highest_creatinine_mg_dl", label="creatinine_change")])
    compiled = compile_spec(spec, frame)
    sql_rows = run_sql(compiled.sql)["rows"]
    table = run_spec_pandas(spec, frame)
    assert [r["primary_diagnosis_category"] for r in sql_rows] == list(table["primary_diagnosis_category"])
    for sql_row, (_, row) in zip(sql_rows, table.iterrows()):
        assert _close(sql_row["mortality_rate"], row["mortality_rate"]) and _close(sql_row["creatinine_change"], row["creatinine_change"])


# What the local model actually wrote for the long ventilation question with a minimum group size and a creatinine change.
GEMMA_FORM = (
    '{"fits":true,"cohort":[{"column":"age_years","op":">=","value":"65"},{"column":"admission_sofa_score","op":">=",'
    '"value":"8"},{"column":"mechanical_ventilation","op":"=","value":"1"},{"column":"vasopressor_use","op":"=",'
    '"value":"1"},{"column":"icu_day","op":"<=","value":"3"}],"cohort_first_days":3,"group_by":'
    '["primary_diagnosis_category"],"measures":[{"kind":"mean_patient","column":"in_hospital_death","conditions":'
    '[{"column":"in_hospital_death","op":"=","value":"1"}],"first_days":null,"label":"in-hospital mortality rate"},'
    '{"kind":"mean_patient","column":"icu_length_of_stay_days","conditions":[],"first_days":null,"label":"average ICU '
    'length of stay"},{"kind":"mean_patient","column":"charlson_comorbidity_index","conditions":[],"first_days":null,'
    '"label":"average Charlson Comorbidity Index"},{"kind":"mean_patient","column":"lowest_pao2_fio2_ratio",'
    '"conditions":[{"column":"lowest_pao2_fio2_ratio","op":"<","value":"100"}],"first_days":null,"label":"percentage '
    'of patients who experienced severe oxygenation impairment"},{"kind":"mean_patient","column":'
    '"highest_creatinine_mg_dl","conditions":[{"column":"highest_creatinine_mg_dl","op":">=","value":"1"}],'
    '"first_days":null,"label":"average change in serum creatinine between the first and last ICU days"}],'
    '"min_patients":null,"order":"desc","limit":null,"title":"Comparison of outcomes"}'
)
LONG_QUESTION = (
    "Among ICU patients aged 65 or older with an admission SOFA score of at least 8, identify patients who received "
    "mechanical ventilation and vasopressors on the same day within their first three ICU days. Group these patients by "
    "their primary diagnosis category and compare their in-hospital mortality rate, average ICU length of stay, average "
    "Charlson Comorbidity Index, and percentage of patients who experienced severe oxygenation impairment (PaO2/FiO2 "
    "ratio below 100) at any point during their ICU stay. Additionally, calculate the average change in serum creatinine "
    "between the first and last ICU days for each diagnosis category. Only include categories with at least five "
    "qualifying patients, and rank them by mortality rate in descending order."
)


def test_the_sloppy_form_the_local_model_wrote_is_repaired_into_the_intended_query(frame):
    from question.query_spec import apply_question_hints
    from question.query_spec_pandas import run_spec_pandas

    spec = apply_question_hints(Spec.model_validate_json(GEMMA_FORM), LONG_QUESTION)
    assert spec.min_patients == 5 and spec.order == "desc"  # the minimum is read from the question
    compiled = compile_spec(spec, frame)
    sql = compiled.sql
    assert "HAVING COUNT(*) >= 5" in sql and "ORDER BY" in sql and "DESC" in sql
    assert "arg_max(highest_creatinine_mg_dl" in sql  # the change over the stay, not a mean of the column
    assert sql.count("icu_day <= 3") == 1  # the window sits only in the cohort flag, not in the oxygenation measure
    assert "lowest_pao2_fio2_ratio < 100" in sql and "AVG(lowest_pao2_fio2_ratio)" not in sql
    assert run_sql(sql)["status"] == "success"
    # the independent pandas computation of the same reading agrees with the SQL on the same data
    assert len(run_spec_pandas(spec, frame)) == run_sql(sql)["row_count"]


def test_minimum_group_size_is_read_from_the_question():
    from question.relax import minimum_group_size

    assert minimum_group_size(LONG_QUESTION) == 5
    assert minimum_group_size("Compare mortality by group, only including groups with at least 10 patients.") == 10
    assert minimum_group_size("Average age by sex") is None
    assert minimum_group_size("How many patients had at least 5 days in the ICU?") is None


def test_a_measure_labelled_as_a_change_is_a_change_over_the_stay_whatever_kind_was_picked(frame):
    for kind in ("mean_patient", "median_patient", "mean_of_patient_max", "mean_of_patient_min"):
        spec = Spec(fits=True, measures=[M(kind=kind, column="highest_creatinine_mg_dl",
                                           label="average change in serum creatinine between the first and last ICU days")])
        assert "arg_max(highest_creatinine_mg_dl" in compile_spec(spec, frame).sql, kind
    peak = Spec(fits=True, measures=[M(kind="mean_of_patient_max", column="highest_creatinine_mg_dl", label="mean peak creatinine")])
    assert "arg_max" not in compile_spec(peak, frame).sql  # a real peak stays a peak


def test_minimum_and_top_n_are_the_questions_not_the_models(frame):
    from question.query_spec import apply_question_hints

    invented = Spec(fits=True, group_by=["sex"], min_patients=2, limit=1000000, measures=[M(kind="count_patients", label="n")])
    plain = apply_question_hints(invented, "How many patients are there by sex?")
    assert plain.min_patients is None and plain.limit is None  # numbers the question never gave: dropped
    asked = apply_question_hints(Spec(fits=True, group_by=["sex"], measures=[M(kind="count_patients", label="n")]),
                                 "Which top 3 groups have the most patients? Only include groups with at least four patients.")
    assert asked.limit == 3 and asked.min_patients == 4  # left out by the model, plainly asked: filled in
    wrong_number = apply_question_hints(Spec(fits=True, min_patients=9, measures=[M(kind="count_patients")]),
                                        "Only include categories with at least five qualifying patients.")
    assert wrong_number.min_patients == 5


def test_a_time_window_is_never_read_as_a_top_n_limit():
    """The bug that would silently cut a real cohort of 8 categories to 3: "first three ICU days" is not top 3."""
    from question.query_spec import apply_question_hints

    spec = Spec(fits=True, group_by=["sex"], measures=[M(kind="count_patients")])
    for question in (LONG_QUESTION, "Compare mortality by sex among patients on a ventilator within their first 3 days.",
                     "Average heart rate in the first two weeks, by sex."):
        assert apply_question_hints(spec, question).limit is None, question
        assert apply_question_hints(spec.model_copy(update={"limit": 3}), question).limit is None, question  # model's value too
    assert apply_question_hints(spec, "What are the top 5 diagnoses by mortality?").limit == 5


def test_a_minimum_the_question_states_in_other_words_is_kept():
    from question.query_spec import apply_question_hints

    spec = Spec(fits=True, group_by=["sex"], min_patients=10, measures=[M(kind="count_patients")])
    for question in ("Mortality by group with a minimum of 10 patients per group.", "Exclude groups under 10 patients.",
                     "Groups of at least ten patients only."):
        assert apply_question_hints(spec, question).min_patients == 10, question  # the model's number is in the question


# --- measures over ICU days and the extra patient kinds, each against an independent pandas calculation -------------------


def _day(frame):
    return frame


def test_a_daily_average_by_sex_is_over_days_and_matches_pandas(frame):
    from question.query_spec_pandas import run_spec_pandas

    spec = Spec(fits=True, group_by=["sex"], measures=[M(kind="mean_daily", column="highest_heart_rate_bpm", label="mean_hr")])
    compiled = compile_spec(spec, frame)
    assert compiled.counted_by == "value" and compiled.n_column == "day_count"
    expected = frame.groupby("sex").highest_heart_rate_bpm.agg(["mean", "size"]).sort_index()
    got = run_sql(compiled.sql)["rows"]
    assert [r["sex"] for r in got] == list(expected.index)
    for row, (_, truth) in zip(got, expected.iterrows()):
        assert _close(row["mean_hr"], truth["mean"]) and _close(row["day_count"], truth["size"])
    table = run_spec_pandas(spec, frame)
    assert list(table.columns) == compiled.columns and len(table) == len(got)
    assert all(_close(a, b["mean_hr"]) for a, b in zip(table["mean_hr"], got))


def test_a_trend_by_icu_day_and_a_percent_of_days_match_pandas(frame):
    from question.query_spec_pandas import run_spec_pandas

    spec = Spec(fits=True, group_by=["icu_day"], cohort=[C(column="age_years", op=">=", value="50")], measures=[
        pct_days("pct_on_pressors", [C(column="vasopressor_use", op="=", value="1")]),
        M(kind="median_daily", column="highest_lactate_mmol_l", label="median_lactate")])
    compiled = compile_spec(spec, frame)
    rows = frame[frame.age_years >= 50]
    expected = rows.groupby("icu_day").agg(pressors=("vasopressor_use", lambda s: 100 * (s == 1).mean()),
                                           lactate=("highest_lactate_mmol_l", "median"), n=("icu_day", "size")).sort_index()
    got = run_sql(compiled.sql)["rows"]
    assert [r["icu_day"] for r in got] == list(expected.index)
    for row, (_, truth) in zip(got, expected.iterrows()):
        assert _close(row["pct_on_pressors"], truth.pressors) and _close(row["median_lactate"], truth.lactate) and _close(row["day_count"], truth.n)
    table = run_spec_pandas(spec, frame)
    assert all(_close(a, b["pct_on_pressors"]) and _close(c_, b["median_lactate"]) for a, c_, b in zip(table["pct_on_pressors"], table["median_lactate"], got))


def pct_days(label, conditions, first_days=None):
    return M(kind="percent_days", conditions=conditions, first_days=first_days, label=label)


def test_patient_days_counts_and_a_same_day_event_cohort_match_pandas(frame):
    from question.query_spec_pandas import run_spec_pandas

    spec = Spec(fits=True, group_by=["primary_diagnosis_category"], cohort_first_days=3, min_patients=2,
                cohort=[C(column="mechanical_ventilation", op="=", value="1"), C(column="vasopressor_use", op="=", value="1")],
                measures=[M(kind="count_days", label="patient_days")])
    compiled = compile_spec(spec, frame)
    assert compiled.counted_by == "patient_days" and compiled.n_column is None
    event = frame[(frame.mechanical_ventilation == 1) & (frame.vasopressor_use == 1) & (frame.icu_day <= 3)].patient_id.unique()
    rows = frame[frame.patient_id.isin(event)]
    grouped = rows.groupby("primary_diagnosis_category").agg(days=("icu_day", "size"), patients=("patient_id", "nunique"))
    grouped = grouped[grouped.patients >= 2].sort_index()
    got = run_sql(compiled.sql)["rows"]
    assert [(r["primary_diagnosis_category"], r["patient_days"]) for r in got] == [(k, v) for k, v in grouped.days.items()]
    table = run_spec_pandas(spec, frame)
    assert [(r.primary_diagnosis_category, r.patient_days) for r in table.itertuples()] == [(k, float(v)) for k, v in grouped.days.items()]


def test_day_and_patient_measures_are_never_mixed_and_a_daily_group_must_be_the_day(frame):
    with pytest.raises(DoesNotFit):
        compile_spec(Spec(fits=True, measures=[M(kind="count_days"), M(kind="count_patients")]), frame)
    with pytest.raises(DoesNotFit):
        compile_spec(Spec(fits=True, group_by=["highest_lactate_mmol_l"], measures=[M(kind="count_days")]), frame)
    with pytest.raises(DoesNotFit):  # a patient-level column has no day-by-day average
        compile_spec(Spec(fits=True, measures=[M(kind="mean_daily", column="age_years")]), frame)


def test_a_plain_daily_column_average_becomes_a_daily_mean_and_extra_patient_kinds_work(frame):
    from question.query_spec_pandas import run_spec_pandas

    sloppy = Spec(fits=True, group_by=["sex"], measures=[M(kind="mean_patient", column="highest_heart_rate_bpm", label="average heart rate")])
    assert "AVG(highest_heart_rate_bpm)" in compile_spec(sloppy, frame).sql and "per_patient" not in compile_spec(sloppy, frame).sql
    spec = Spec(fits=True, group_by=["sex"], measures=[M(kind="max_patient", column="age_years", label="oldest"),
                                                        M(kind="min_patient", column="age_years", label="youngest"),
                                                        M(kind="stddev_patient", column="age_years", label="spread")])
    compiled = compile_spec(spec, frame)
    patients = frame.drop_duplicates("patient_id")
    expected = patients.groupby("sex").age_years.agg(["max", "min", "std"]).sort_index()
    got = run_sql(compiled.sql)["rows"]
    for row, (_, truth) in zip(got, expected.iterrows()):
        assert _close(row["oldest"], truth["max"]) and _close(row["youngest"], truth["min"]) and _close(row["spread"], truth["std"])
    table = run_spec_pandas(spec, frame)
    assert all(_close(a, b["spread"]) for a, b in zip(table["spread"], got))


def test_day_wording_is_only_routed_to_the_form_when_the_day_route_is_on(monkeypatch):
    from question.query_spec import unsupported_question

    monkeypatch.delenv("SECUREQUERY_SPEC_DAY", raising=False)
    assert unsupported_question("Show the trend of lactate by ICU day") and unsupported_question("How many patient-days were ventilated?")
    monkeypatch.setenv("SECUREQUERY_SPEC_DAY", "on")
    assert not unsupported_question("Show the trend of lactate by ICU day")
    assert unsupported_question("What is the ratio of vasopressor patients to ventilated patients?")  # never on the form
    assert unsupported_question("Is age correlated with BMI?")


# --- the sanity layer: what a small model's form must satisfy before it is trusted -------------------------------------
# Every case below is a form the local model really produced for a bank question.


def _hinted(spec, question, frame):
    from question.query_spec import apply_question_hints

    return apply_question_hints(spec, question, frame)


def test_an_operator_written_inside_the_value_is_the_operator(frame):
    spec = Spec(fits=True, cohort=[C(column="admission_sofa_score", op="=", value=">=8"),
                                   C(column="highest_lactate_mmol_l", op="=", value="> 2.5")],
                measures=[M(kind="count_patients", label="n")])
    sql = compile_spec(_hinted(spec, "How many patients had SOFA of 8 or more and lactate above 2.5 at some point?", frame), frame).sql
    assert "admission_sofa_score >= 8" in sql and "highest_lactate_mmol_l > 2.5" in sql


def test_placeholder_conditions_are_dropped(frame):
    spec = Spec(fits=True, cohort=[C(column="age_years", op="=", value="all"), C(column="age_years", op="=", value="%s")],
                measures=[mean("m", "age_years")])
    sql = compile_spec(_hinted(spec, "What is the average age of the patients?", frame), frame).sql
    assert "WHERE" not in sql.split("FROM per_patient")[0]


def test_listing_every_category_as_conditions_is_the_group_not_a_filter(frame):
    labels = sorted(frame["primary_diagnosis_category"].dropna().unique())
    spec = Spec(fits=True, group_by=["primary_diagnosis_category"],
                cohort=[C(column="primary_diagnosis_category", op="=", value=label) for label in labels],
                measures=[mean("m", "hospital_length_of_stay_days")])
    out = _hinted(spec, "Show the mean hospital length of stay for each primary diagnosis category.", frame)
    assert out.cohort == []
    assert len(run_sql(compile_spec(out, frame).sql)["rows"]) == len(labels)


def test_contradictory_conditions_are_refused_not_run(frame):
    spec = Spec(fits=True, cohort=[C(column="sex", op="=", value="Female"), C(column="sex", op="=", value="Male")],
                measures=[M(kind="count_patients")])
    with pytest.raises(DoesNotFit):
        compile_spec(_hinted(spec, "How many female and male patients are there?", frame), frame)


def test_a_condition_the_percent_already_measures_is_not_also_a_cohort_filter(frame):
    spec = Spec(fits=True, cohort=[C(column="in_hospital_death", op="=", value="1")],
                measures=[pct("pct_died", DEATH)])
    out = _hinted(spec, "What percent of patients died during their hospital stay?", frame)
    assert out.cohort == []  # otherwise the answer is trivially 100
    truth = 100 * frame.drop_duplicates("patient_id").in_hospital_death.mean()
    assert _close(run_sql(compile_spec(out, frame).sql)["rows"][0]["pct_died"], truth)


def test_numbers_must_be_numbers_the_question_stated(frame):
    spec = Spec(fits=True, cohort=[C(column="bmi", op=">=", value="0.3")], measures=[pct("pct_died", DEATH)])
    with pytest.raises(DoesNotFit):
        _hinted(spec, "What percentage of obese patients (BMI 30 or more) died in hospital?", frame)
    ok = Spec(fits=True, cohort=[C(column="bmi", op=">=", value="30")], measures=[pct("pct_died", DEATH)])
    assert _hinted(ok, "What percentage of obese patients (BMI 30 or more) died in hospital?", frame).cohort
    flag = Spec(fits=True, cohort=[C(column="mechanical_ventilation", op="=", value="1")], measures=[M(kind="count_patients")])
    assert _hinted(flag, "How many patients were ever ventilated?", frame).cohort  # 0/1 flags need no stated number


def test_labels_must_be_mentioned_in_the_question(frame):
    spec = Spec(fits=True, cohort=[C(column="primary_diagnosis_category", op="=", value="Sepsis")], measures=[M(kind="count_patients")])
    with pytest.raises(DoesNotFit):
        _hinted(spec, "How many patients are there?", frame)
    assert _hinted(spec, "How many sepsis patients are there?", frame).cohort


def test_grouping_needs_grouping_wording_and_a_group_is_never_the_measured_column(frame):
    spec = Spec(fits=True, group_by=["sex"], measures=[M(kind="count_patients", label="n")])
    assert _hinted(spec, "How many patients are in the dataset?", frame).group_by == []
    assert _hinted(spec, "How many patients are there for each sex?", frame).group_by == ["sex"]
    assert _hinted(spec, "Which sex has the most patients?", frame).group_by == ["sex"]
    clash = Spec(fits=True, group_by=["age_years"], measures=[mean("m", "age_years")])
    assert _hinted(clash, "Mean age of the patients.", frame).group_by == []
    with pytest.raises(DoesNotFit):  # the nonsense group is dropped, but the question names a real breakdown: incomplete
        _hinted(clash, "Mean age of patients by diagnosis.", frame)


def test_patient_day_wording_counts_days_and_a_group_by_day_is_a_daily_measure(frame):
    spec = Spec(fits=True, cohort=[C(column="sex", op="=", value="Male")], measures=[M(kind="count_patients", label="n")])
    out = _hinted(spec, "How many patient-days did male patients account for?", frame)
    assert [m.kind for m in out.measures] == ["count_days"]
    trend = Spec(fits=True, group_by=["icu_day"], measures=[M(kind="mean_patient", column="highest_lactate_mmol_l", label="m")])
    assert "per_patient" not in compile_spec(_hinted(trend, "Average lactate by ICU day.", frame), frame).sql
    vacuous = Spec(fits=True, group_by=["sex"], cohort=[C(column="icu_day", op=">=", value="1")], measures=[M(kind="mean_daily", column="total_urine_output_ml", label="m")])
    assert _hinted(vacuous, "Median urine output by sex.", frame).cohort == []


def test_duplicate_measures_are_merged(frame):
    spec = Spec(fits=True, group_by=["sex"], measures=[mean("a", "bmi"), mean("b", "bmi")])
    assert len(_hinted(spec, "Average BMI by sex.", frame).measures) == 1


def test_follow_ups_and_comparisons_the_form_cannot_say_are_refused_from_the_wording():
    from question.query_spec import unsupported_question

    for text in ("Now split that by sex", "For every woman in the data, how many men are there?",
                 "How many times higher is the death rate in ventilated patients than in the rest?"):
        assert unsupported_question(text), text
    assert not unsupported_question("How many patients are there for each sex?")


# --- round two, from the questions the local model still got wrong ----------------------------------------------------


def test_a_named_breakdown_the_form_lacks_is_refused_not_answered_as_one_number(frame):
    spec = Spec(fits=True, measures=[pct("pct", DEATH)])
    for question in ("Percentage of patients who died, split by sex.",
                     "Share of patients with urine output under 1000 mL on one day, per admission source.",
                     "How does the mean heart rate move over the first 5 ICU days?"):
        with pytest.raises(DoesNotFit):
            _hinted(spec, question, frame)
    # no breakdown asked for, or the breakdown is the patient itself: fine
    assert _hinted(spec, "What percent of patients died?", frame)
    assert _hinted(spec, "Average length of stay for each patient who died.", frame)


def test_equivalent_binary_conditions_are_one_condition(frame):
    spec = Spec(fits=True, cohort=[C(column="mechanical_ventilation", op=">", value="0")],
                measures=[pct("pct_vent", [C(column="mechanical_ventilation", op=">=", value="1")])])
    out = _hinted(spec, "What percentage of patient days involved mechanical ventilation?", frame)
    assert out.cohort == [] and out.measures[0].conditions[0].op == "="


def test_a_cohort_condition_that_contradicts_the_measure_on_the_same_column_is_refused_or_corrected(frame):
    spec = Spec(fits=True, cohort=[C(column="lowest_pao2_fio2_ratio", op=">", value="150")],
                measures=[pct("p", [C(column="lowest_pao2_fio2_ratio", op="<", value="150")])])
    # the wording says "below 150": the cohort's ">" was the model's slip, so it is corrected, and a cohort that repeats the
    # measure's own condition is dropped (the share is over everyone)
    out = _hinted(spec, "What share of patients had a P/F ratio below 150 at any point?", frame)
    assert out.cohort == [] and [(x.op, x.value) for x in out.measures[0].conditions] == [("<", "150")]
    # with no wording to settle it the form still contradicts itself and is refused
    with pytest.raises(DoesNotFit):
        _hinted(spec, "What share of patients had a P/F ratio of 150 at any point?", frame)


def test_a_window_the_question_states_but_the_form_lacks_is_applied_where_it_belongs(frame):
    measure = pct("p", [C(column="highest_lactate_mmol_l", op=">", value="3")])
    out = _hinted(Spec(fits=True, measures=[measure]), "What percent of patients had lactate over 3 within the first 2 ICU days?", frame)
    assert out.measures[0].first_days == 2 and out.cohort_first_days is None
    event = Spec(fits=True, cohort=[C(column="mechanical_ventilation", op="=", value="1"), C(column="vasopressor_use", op="=", value="1")],
                 measures=[pct("d", DEATH)])
    assert _hinted(event, "Mortality among patients ventilated and on pressors the same day in their first 3 ICU days.", frame).cohort_first_days == 3
    already = Spec(fits=True, measures=[measure.model_copy(update={"first_days": 2})])
    assert _hinted(already, "Share with lactate over 3 within the first 2 days?", frame).measures[0].first_days == 2


def test_their_lowest_or_peak_value_is_a_per_patient_extreme_not_a_daily_mean(frame):
    spec = Spec(fits=True, cohort=[C(column="admission_sofa_score", op=">=", value="8")],
                measures=[M(kind="mean_patient", column="lowest_map_mmhg", label="mean_of_their_lowest_map")])
    sql = compile_spec(_hinted(spec, "For patients with an admission SOFA of 8 or more, what is the mean of their lowest MAP?", frame), frame).sql
    assert "MIN(lowest_map_mmhg)" in sql and "per_patient" in sql
    plain = Spec(fits=True, group_by=["sex"], measures=[M(kind="mean_patient", column="highest_heart_rate_bpm", label="hr")])
    assert "AVG(highest_heart_rate_bpm)" in compile_spec(_hinted(plain, "Average heart rate by sex.", frame), frame).sql


def test_a_cohort_window_with_no_same_day_event_moves_onto_the_daily_measures(frame):
    """The model writes "first 2 days" as a cohort window; with no event cohort it would be silently ignored."""
    from question.query_spec_pandas import run_spec_pandas

    spec = Spec(fits=True, cohort_first_days=2, group_by=["primary_diagnosis_category"],
                measures=[M(kind="mean_of_patient_max", column="highest_lactate_mmol_l", label="peak")])
    compiled = compile_spec(spec, frame)
    assert "icu_day <= 2" in compiled.sql
    early = frame[frame.icu_day <= 2].groupby(["primary_diagnosis_category", "patient_id"]).highest_lactate_mmol_l.max()
    expected = early.groupby("primary_diagnosis_category").mean().sort_index()
    got = run_sql(compiled.sql)["rows"]
    assert [_close(r["peak"], expected[r["primary_diagnosis_category"]]) for r in got] == [True] * len(expected)
    assert all(_close(a, b["peak"]) for a, b in zip(run_spec_pandas(spec, frame)["peak"], got))
    # with a real same-day event the window stays on the cohort, as before
    event = Spec(fits=True, cohort_first_days=3, cohort=[C(column="mechanical_ventilation", op="=", value="1"),
                                                         C(column="vasopressor_use", op="=", value="1")], measures=[pct("d", DEATH)])
    assert compile_spec(event, frame).sql.count("icu_day <= 3") == 1


def test_patient_day_wording_converts_percentages_and_means_too(frame):
    spec = Spec(fits=True, measures=[pct("p", [C(column="mechanical_ventilation", op="=", value="1")])])
    out = _hinted(spec, "What percentage of patient-days involved mechanical ventilation?", frame)
    assert [m.kind for m in out.measures] == ["percent_days"]
    truth = 100 * (frame.mechanical_ventilation == 1).mean()
    assert _close(run_sql(compile_spec(out, frame).sql)["rows"][0]["p"], truth)


def test_among_patients_with_no_cohort_anywhere_is_an_incomplete_form(frame):
    spec = Spec(fits=True, measures=[M(kind="mean_of_patient_min", column="lowest_gcs", label="m")])
    with pytest.raises(DoesNotFit):
        _hinted(spec, "Among patients who died, what's the average of the lowest GCS each patient had?", frame)
    fine = spec.model_copy(update={"cohort": [C(column="in_hospital_death", op="=", value="1")]})
    assert _hinted(fine, "Among patients who died, what's the average of the lowest GCS each patient had?", frame).cohort
    assert _hinted(spec, "What's the average of the lowest GCS each patient had?", frame)  # no cohort asked for


def test_meaningless_conditions_on_a_mean_measure_are_discarded_not_validated(frame):
    """The exact form the local model wrote for the base ventilation question: every mean carries a stray `= 1`."""
    from question.query_spec_pandas import run_spec_pandas

    base_question = ("Among ICU patients aged 65 or older with an admission SOFA score of at least 8, identify patients who "
                     "received mechanical ventilation and vasopressors on the same day within their first three ICU days. "
                     "Group these patients by their primary diagnosis category and compare their in-hospital mortality rate, "
                     "average ICU length of stay, average Charlson Comorbidity Index, and percentage of patients who "
                     "experienced severe oxygenation impairment (PaO2/FiO2 ratio below 100) at any point during their ICU stay.")
    spec = Spec(
        fits=True, cohort_first_days=3, group_by=["primary_diagnosis_category"],
        cohort=[C(column="age_years", op=">=", value="65"), C(column="admission_sofa_score", op=">=", value="8"),
                C(column="mechanical_ventilation", op="=", value="1"), C(column="vasopressor_use", op="=", value="1"),
                C(column="icu_day", op="<=", value="3")],
        measures=[
            M(kind="mean_patient", column="in_hospital_death", conditions=[C(column="in_hospital_death", op="=", value="1")]),
            M(kind="mean_patient", column="icu_length_of_stay_days", conditions=[C(column="icu_length_of_stay_days", op="=", value="1")]),
            M(kind="mean_patient", column="charlson_comorbidity_index", conditions=[C(column="charlson_comorbidity_index", op="=", value="1")]),
            M(kind="percent_patients", column="lowest_pao2_fio2_ratio", conditions=[C(column="lowest_pao2_fio2_ratio", op="<", value="100")]),
        ])
    out = _hinted(spec, base_question, frame)
    assert [m.kind for m in out.measures] == ["percent_patients", "mean_patient", "mean_patient", "percent_patients"]
    assert out.measures[1].conditions == [] and out.measures[2].conditions == []
    compiled = compile_spec(out, frame)
    assert run_sql(compiled.sql)["status"] == "success" and len(run_spec_pandas(out, frame)) == run_sql(compiled.sql)["row_count"]
    # a real condition the question never states is still refused
    invented = Spec(fits=True, cohort=[C(column="bmi", op=">=", value="0.3")], measures=[M(kind="count_patients")])
    with pytest.raises(DoesNotFit):
        _hinted(invented, "How many obese patients (BMI 30 or more) are there?", frame)


# --- the form with the dictionary's columns as the only allowed names --------------------------------------------------


def test_the_enum_form_only_allows_the_datasets_columns_and_hands_back_plain_strings():
    from pydantic import ValidationError

    from question.query_spec import spec_model_for

    frame = read_data()
    model = spec_model_for(frame.columns)
    spec = model.model_validate({
        "cohort": [{"column": "age_years", "op": ">=", "value": "65"}], "group_by": ["sex"],
        "measures": [{"kind": "mean_patient", "column": "bmi", "label": "x"}]})
    assert isinstance(spec, Spec) and type(spec.cohort[0].column) is str and spec.group_by == ["sex"] and spec.measures[0].column == "bmi"
    with pytest.raises(ValidationError):
        model.model_validate({"cohort": [{"column": "invented_column", "op": "=", "value": "1"}]})
    with pytest.raises(ValidationError):
        model.model_validate({"group_by": ["nope"]})
    schema = model.model_json_schema()
    assert len(schema["$defs"]["Column"]["enum"]) == len(frame.columns)  # one shared list, not one per field
    assert "fits" in schema["properties"]  # the signal for 'this form cannot say it' is still there


def test_the_plain_form_is_used_for_no_columns_or_far_too_many():
    from question.query_spec import MAX_ENUM_COLUMNS, spec_model_for

    assert spec_model_for([]) is Spec
    assert spec_model_for([f"c{i}" for i in range(MAX_ENUM_COLUMNS + 1)]) is Spec


def test_the_column_context_picks_the_enum_form_only_while_it_is_active():
    from question.query_spec import spec_schema, use_spec_columns

    assert spec_schema() is Spec
    with use_spec_columns(["a", "b"]):
        assert spec_schema() is not Spec and issubclass(spec_schema(), Spec)
    assert spec_schema() is Spec


def test_a_form_that_says_it_does_not_fit_is_honoured_unless_the_setting_is_off(monkeypatch):
    from question.query_spec import model_gave_up

    assert model_gave_up(Spec(fits=False)) and not model_gave_up(Spec())
    monkeypatch.setenv("SECUREQUERY_SPEC_HONOUR_FITS", "off")
    assert not model_gave_up(Spec(fits=False))


def test_the_form_schema_stays_close_to_the_size_providers_cache():
    import json

    import tiktoken

    from question.query_spec import spec_model_for

    encoder = tiktoken.get_encoding("o200k_base")
    size = len(encoder.encode(json.dumps(spec_model_for(read_data().columns).model_json_schema(), separators=(",", ":"))))
    assert size < 1900, size  # measured at about 1.5k with all the plan shapes; the plain form of before was about 0.85k


# --- a change between two days, the comparison with everyone else, and bands -----------------------------------------

import question_bank.bank as bank  # noqa: E402


def _deterioration_spec(**overrides):
    base = dict(
        cohort=[C(column="icu_length_of_stay_days", op=">=", value="3")],
        changes=[Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="rise", at_least=10),  # wrong on purpose
                 Change(column="highest_creatinine_mg_dl", from_day=1, to_day=3, direction="fall", at_least=0.3)],
        measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                  M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa"),
                  M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                  M(kind="percent_patients", conditions=[C(column="mechanical_ventilation", op="=", value="1")], label="pct_ventilated")])
    base.update(overrides)
    return Spec(**base)


def test_the_questions_wording_settles_direction_days_comparison_and_bands():
    from question.query_spec import apply_question_hints

    frame = read_data()
    spec = apply_question_hints(_deterioration_spec(), bank.Q_DETERIORATION, frame)
    assert [(x.column, x.direction, x.at_least, x.from_day, x.to_day) for x in spec.changes] == [
        ("lowest_map_mmhg", "fall", 10.0, 1, 3), ("highest_creatinine_mg_dl", "rise", 0.3, 1, 3)]
    assert spec.compare_to_rest is True
    assert spec.group_by_bands.column == "age_years" and spec.group_by_bands.edges == [40, 65]
    assert spec.group_by_bands.labels == ["under 40", "40–64", "65 or older"]


def test_the_stay_limit_in_the_opening_clause_becomes_a_filter_when_the_model_left_it_out():
    from question.query_spec import apply_question_hints

    spec = apply_question_hints(_deterioration_spec(cohort=[]), bank.Q_DETERIORATION, read_data())
    assert [(x.column, x.op, x.value) for x in spec.cohort] == [("icu_length_of_stay_days", ">=", "3")]


def test_a_change_the_question_never_states_is_refused_not_run():
    from question.query_spec import apply_question_hints

    frame = read_data()
    invented = _deterioration_spec(changes=[Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="fall", at_least=25)])
    with pytest.raises(DoesNotFit):
        apply_question_hints(invented, bank.Q_DETERIORATION, frame)
    # the question describes a change and the form has none: the words fill it in (column, days, direction, size)
    filled = apply_question_hints(_deterioration_spec(changes=[]), bank.Q_DETERIORATION, frame)
    assert [(x.column, x.direction, x.at_least, x.from_day, x.to_day) for x in filled.changes] == [
        ("lowest_map_mmhg", "fall", 10.0, 1, 3), ("highest_creatinine_mg_dl", "rise", 0.3, 1, 3)]


def test_comparison_and_bands_are_never_invented_when_the_question_does_not_ask():
    from question.query_spec import apply_question_hints

    question = ("Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial "
                "pressure decreased by at least 10 mmHg between ICU day 1 and day 3. Calculate the in-hospital mortality rate.")
    spec = apply_question_hints(_deterioration_spec(
        changes=[Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="fall", at_least=10)],
        compare_to_rest=True), question, read_data())
    assert spec.compare_to_rest is False and spec.group_by_bands is None
    # model-invented bands: the question gives no age ranges, so they are cleared (the form is recovered, not refused)
    cleared = apply_question_hints(_deterioration_spec(
        changes=[Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="fall", at_least=10)],
        group_by_bands=Bands(column="age_years", edges=[40], labels=["young", "old"])), question, read_data())
    assert cleared.group_by_bands is None


def test_deterioration_compiles_to_the_same_numbers_as_independent_pandas():
    from question.query_spec import apply_question_hints
    from question.query_spec_pandas import run_spec_pandas

    frame = read_data()
    spec = apply_question_hints(_deterioration_spec(), bank.Q_DETERIORATION, frame)
    compiled = compile_spec(spec, frame)
    assert compiled.key_columns == ["comparison_group", "age_group"] and compiled.counted_by == "value"
    assert "WHERE icu_length_of_stay_days >= 3" in compiled.sql  # the population limit is a filter, not only a flag
    truth = bank.t_deterioration(frame)
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    from question_bank.run import frames_equal, result_frame

    assert frames_equal(result_frame(sql), truth, ("comparison_group", "age_group"), False)
    assert frames_equal(run_spec_pandas(spec, frame), truth, ("comparison_group", "age_group"), False)
    assert truth["patient_count"].sum() == (bank.patients(frame).icu_length_of_stay_days >= 3).sum()  # the comparison covers everyone eligible
    assert analytical_problem(bank.Q_DETERIORATION, compiled.sql) is None
    assert validate_sql(compiled.sql)["valid"]


def test_without_a_comparison_only_the_patients_who_met_every_change_are_summarised():
    from question.query_spec_pandas import run_spec_pandas

    frame = read_data()
    spec = _deterioration_spec(
        changes=[Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="fall", at_least=5)],
        measures=[M(kind="count_patients", label="n")])
    sql_value = float(run_sql(compile_spec(spec, frame).sql)["rows"][0]["n"])
    one = bank.patients(frame)
    day = lambda n: frame[frame.icu_day == n].groupby("patient_id").lowest_map_mmhg.max().reindex(one.index)  # noqa: E731
    expected = float(((one.icu_length_of_stay_days >= 3) & ((day(1) - day(3)) >= 5)).sum())
    assert sql_value == expected == float(run_spec_pandas(spec, frame).iloc[0, 0])


def test_a_patient_missing_either_day_does_not_meet_a_change():
    from question.query_spec_pandas import run_spec_pandas

    frame = pd.DataFrame({
        "patient_id": ["a", "a", "a", "b", "b", "c", "c", "c"], "icu_day": [1, 2, 3, 1, 2, 1, 2, 3],
        "lowest_map_mmhg": [80, 70, 60, 80, 60, 80, 79, 79], "age_years": [50, 50, 50, 70, 70, 30, 30, 30]})
    spec = Spec(changes=[Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="fall", at_least=10)],
                measures=[M(kind="count_patients", label="n")])
    assert float(run_sql_on(frame, compile_spec(spec, frame).sql)["rows"][0]["n"]) == 1.0  # only 'a': 'b' has no day 3
    assert float(run_spec_pandas(spec, frame).iloc[0, 0]) == 1.0


def run_sql_on(frame, sql):
    import duckdb

    with duckdb.connect() as con:
        con.register("patients", frame)
        out = con.execute(sql).df()
    return {"rows": out.to_dict("records")}


def test_bands_put_a_value_on_an_edge_in_the_upper_band_and_keep_a_missing_value_as_its_own_group():
    from question.query_spec_pandas import run_spec_pandas

    frame = pd.DataFrame({"patient_id": list("abcde"), "icu_day": [1] * 5, "age_years": [39, 40, 64, 65, None]})
    spec = Spec(group_by_bands=Bands(column="age_years", edges=[40, 65], labels=["under 40", "40-64", "65 or older"]),
                measures=[M(kind="count_patients", label="n")])
    sql = run_sql_on(frame, compile_spec(spec, frame).sql)["rows"]
    pandas_rows = run_spec_pandas(spec, frame)
    expected = {"under 40": 1.0, "40-64": 2.0, "65 or older": 1.0}
    assert {r["age_group"]: float(r["n"]) for r in sql if r["age_group"] is not None and r["age_group"] == r["age_group"]} == expected
    known = pandas_rows[pandas_rows["age_group"].notna()]
    assert dict(zip(known["age_group"], known["n"])) == expected
    # the patient with no age is neither put in a band nor lost: it is its own group on both sides
    assert sum(1 for r in sql if r["age_group"] is None or r["age_group"] != r["age_group"]) == 1
    assert pandas_rows["age_group"].isna().sum() == 1


def test_bad_bands_and_changes_are_refused_by_the_compiler_itself():
    frame = read_data()
    for spec in (
        Spec(group_by_bands=Bands(column="sex", edges=[1], labels=["a", "b"]), measures=[M(kind="count_patients")]),
        Spec(group_by_bands=Bands(column="age_years", edges=[65, 40], labels=["a", "b", "c"]), measures=[M(kind="count_patients")]),
        Spec(group_by_bands=Bands(column="age_years", edges=[40], labels=["only"]), measures=[M(kind="count_patients")]),
        Spec(changes=[Change(column="age_years", from_day=1, to_day=3, direction="fall", at_least=1)], measures=[M(kind="count_patients")]),
        Spec(changes=[Change(column="lowest_map_mmhg", from_day=2, to_day=2, direction="fall", at_least=1)], measures=[M(kind="count_patients")]),
        Spec(compare_to_rest=True, measures=[M(kind="count_patients")]),
    ):
        with pytest.raises(DoesNotFit):
            compile_spec(spec, frame)


# --- a share of a subset ----------------------------------------------------------------------------------------------


def test_share_of_a_subset_adds_up_to_100_and_matches_pandas():
    from question.query_spec import apply_question_hints
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    frame = read_data()
    spec = Spec(cohort=[C(column="mechanical_ventilation", op="=", value="1")], group_by=["icu_discharge_location"],
                measures=[M(kind="share_of_subset", conditions=[C(column="in_hospital_death", op="=", value="0")], label="share_pct")])
    spec = apply_question_hints(spec, bank.Q_VENT_SURVIVOR_SHARE, frame)
    compiled = compile_spec(spec, frame)
    assert "SUM(patient_count) OVER ()" in compiled.sql and compiled.counted_by == "percent"
    truth = bank.t_vent_survivor_share(frame)
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, ("icu_discharge_location",), False)
    assert frames_equal(run_spec_pandas(spec, frame), truth, ("icu_discharge_location",), False)
    assert abs(sum(float(r["share_pct"]) for r in sql["rows"]) - 100.0) < 1e-9
    assert "Death" not in {r["icu_discharge_location"] for r in sql["rows"]}  # the dead are not in the subset
    assert analytical_problem(bank.Q_VENT_SURVIVOR_SHARE, compiled.sql) is None
    assert validate_sql(compiled.sql)["valid"]


def test_a_share_of_a_subset_needs_one_group_one_measure_and_the_subset_conditions():
    frame = read_data()
    for spec in (
        Spec(measures=[M(kind="share_of_subset", conditions=DEATH)]),  # no group
        Spec(group_by=["sex"], measures=[M(kind="share_of_subset")]),  # no subset conditions
        Spec(group_by=["sex"], measures=[M(kind="share_of_subset", conditions=DEATH), M(kind="count_patients")]),
    ):
        with pytest.raises(DoesNotFit):
            compile_spec(spec, frame)


# --- the operator comes from the words next to the number --------------------------------------------------------------


def _stay_spec(op, column="icu_length_of_stay_days", value="3"):
    return Spec(cohort=[C(column=column, op=op, value=value)], measures=[pct("mortality_rate", DEATH)])


@pytest.mark.parametrize("question,column,value,model_op,expected_op", [
    ("Among patients who stayed in the ICU for at least three days, what is the mortality rate?", "icu_length_of_stay_days", "3", ">", ">="),
    ("Among patients aged 65 or older, what is the mortality rate?", "age_years", "65", ">", ">="),
    ("Among patients with an admission SOFA score of at least 8, what is the mortality rate?", "admission_sofa_score", "8", ">", ">="),
    ("Among patients older than 65, what is the mortality rate?", "age_years", "65", ">=", ">"),
    ("Among patients who stayed in the ICU no more than five days, what is the mortality rate?", "icu_length_of_stay_days", "5", "<", "<="),
    ("Among patients under 40, what is the mortality rate?", "age_years", "40", "<=", "<"),
    ("Among patients with more than 3 comorbidities on the Charlson index, what is the mortality rate?", "charlson_comorbidity_index", "3", ">=", ">"),
    ("Among patients with a Charlson index of 3 or more, what is the mortality rate?", "charlson_comorbidity_index", "3", ">", ">="),
    ("Among patients with a Charlson index of 3 or less, what is the mortality rate?", "charlson_comorbidity_index", "3", "<", "<="),
])
def test_the_operator_follows_the_words_next_to_the_number(question, column, value, model_op, expected_op, frame):
    out = _hinted(_stay_spec(model_op, column, value), question, frame)
    assert [(x.column, x.op, x.value) for x in out.cohort] == [(column, expected_op, value)]


def test_an_operator_the_words_do_not_settle_stays_the_models(frame):
    # the number 3 is also in "first three ICU days": that is a window, not a comparison, so the model's operator stays
    question = "Among patients who stayed in the ICU for three days, what is the mortality rate in the first three ICU days?"
    assert _hinted(_stay_spec(">="), question, frame).cohort[0].op == ">="
    # the same number with two different operators for the same column is ambiguous: nothing is rewritten
    question = "Among patients with a Charlson index of at least 3, and not more than 3 comorbidities counted, what is the mortality rate?"
    assert _hinted(_stay_spec(">", "charlson_comorbidity_index"), question, frame).cohort[0].op == ">"


def test_at_least_three_days_keeps_the_66_patients_with_a_stay_of_three_or_more(frame):
    one = frame.drop_duplicates("patient_id")
    assert int((one.icu_length_of_stay_days >= 3).sum()) == 66 and int((one.icu_length_of_stay_days > 3).sum()) == 49
    question = "Among patients who stayed in the ICU for at least three days, how many patients are there?"
    spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">", value="3")], measures=[M(kind="count_patients", label="n")])
    out = _hinted(spec, question, frame)
    assert float(run_sql(compile_spec(out, frame).sql)["rows"][0]["n"]) == 66.0


# --- Q2 as the local model wrote it: wrong operator, invented level conditions, no change -----------------------------


def _q2_as_written_by_the_model():
    return Spec(
        cohort=[C(column="icu_length_of_stay_days", op=">", value="3"),
                C(column="lowest_systolic_bp_mmhg", op=">=", value="10"),
                C(column="highest_creatinine_mg_dl", op=">=", value="0.3")],
        measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                  M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa"),
                  M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                  M(kind="percent_patients", conditions=[C(column="mechanical_ventilation", op="=", value="1")], label="pct_ventilated")])


def test_the_q2_form_the_local_model_wrote_is_repaired_into_the_question_and_equals_pandas(frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    spec = _hinted(_q2_as_written_by_the_model(), bank.Q_DETERIORATION, frame)
    assert [(x.column, x.op, x.value) for x in spec.cohort] == [("icu_length_of_stay_days", ">=", "3")]  # no invented levels
    assert [(x.column, x.direction, x.at_least, x.from_day, x.to_day) for x in spec.changes] == [
        ("lowest_map_mmhg", "fall", 10.0, 1, 3), ("highest_creatinine_mg_dl", "rise", 0.3, 1, 3)]
    assert spec.compare_to_rest is True
    compiled = compile_spec(spec, frame)
    assert "qualifies" not in compiled.sql and "lowest_systolic_bp_mmhg" not in compiled.sql
    truth = bank.t_deterioration(frame)
    keys = ("comparison_group", "age_group")
    assert sorted(truth["patient_count"]) == [1.0, 5.0, 27.0, 33.0]
    assert frames_equal(result_frame(run_sql(compiled.sql)), truth, keys, False)
    assert frames_equal(run_spec_pandas(spec, frame), truth, keys, False)
    met = truth[truth.comparison_group == "Met both"]
    assert len(met) == 1 and met.iloc[0].patient_count == 1.0 and met.iloc[0].mortality_rate == 100.0


def test_the_column_comes_from_the_measure_words_not_from_the_models_pick(frame):
    spec = _q2_as_written_by_the_model().model_copy(update={"changes": [
        Change(column="lowest_systolic_bp_mmhg", from_day=1, to_day=3, direction="fall", at_least=10),  # the wrong pressure
        Change(column="highest_creatinine_mg_dl", from_day=1, to_day=3, direction="rise", at_least=0.3)]})
    out = _hinted(spec, bank.Q_DETERIORATION, frame)
    assert [x.column for x in out.changes] == ["lowest_map_mmhg", "highest_creatinine_mg_dl"]


def test_a_change_phrase_with_no_days_is_not_run(frame):
    question = ("Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial pressure "
                "decreased by at least 10 mmHg. Calculate the mortality rate.")
    with pytest.raises(DoesNotFit):
        _hinted(_q2_as_written_by_the_model(), question, frame)


# --- "compare against the patients who did not meet ..." needs two groups --------------------------------------------


def test_a_comparison_with_those_who_did_not_meet_a_criterion_the_form_cannot_state_is_not_answered_as_one_group(frame):
    question = ("Among patients aged 65 or older, compare patients with an admission SOFA score of at least 8 against "
                "patients who did not meet that criterion, by mortality rate.")
    spec = Spec(cohort=[C(column="age_years", op=">=", value="65"), C(column="admission_sofa_score", op=">=", value="8")],
                measures=[pct("mortality_rate", DEATH)])
    with pytest.raises(DoesNotFit):
        _hinted(spec, question, frame)
    # the same wording with a change it CAN state fills compare_to_rest
    out = _hinted(_q2_as_written_by_the_model(), bank.Q_DETERIORATION, frame)
    assert out.compare_to_rest is True


def test_changes_are_cleared_when_the_question_has_no_change_wording(frame):
    question = "Among patients with a lactate greater than 4 mmol/L on any day, how many patients are there?"
    spec = Spec(cohort=[C(column="highest_lactate_mmol_l", op=">", value="4")],
                changes=[Change(column="highest_lactate_mmol_l", from_day=1, to_day=3, direction="rise", at_least=4)],
                compare_to_rest=True, measures=[M(kind="count_patients", label="n")])
    out = _hinted(spec, question, frame)
    assert out.changes == [] and out.compare_to_rest is False
    assert [(x.column, x.op, x.value) for x in out.cohort] == [("highest_lactate_mmol_l", ">", "4")]


# --- shapes the form cannot say are refused before any model call ----------------------------------------------------

Q4_TEXT = (
    "Among patients with an admission SOFA score of at least 6, identify whether each patient experienced any of the "
    "following laboratory abnormalities during their first three ICU days:\n- Lactate greater than 4 mmol/L.\n- Creatinine "
    "greater than 2 mg/dL.\n- Platelet count below 100 K/µL.\n- Total bilirubin greater than 2 mg/dL.\n- Bicarbonate below "
    "18 mmol/L.\nGroup patients by the number of distinct abnormalities they experienced, from zero to five. For each group, "
    "calculate the patient count, mortality rate, average Charlson Comorbidity Index, average ICU length of stay, and "
    "percentage requiring vasopressors. Report measurement coverage for each laboratory variable separately, and do not "
    "classify missing measurements as normal results.")


def test_a_list_of_thresholds_and_a_count_of_findings_are_refused_before_asking_the_model():
    from question.query_spec import unsupported_question

    assert not unsupported_question(Q4_TEXT)  # it counts how many of the listed findings each patient met: the form says that
    assert unsupported_question("Did each patient have any of the following: high lactate, high creatinine?")
    assert unsupported_question("List every patient who had any of the following: lactate above 4, creatinine above 2.")
    assert unsupported_question("Group patients by the number of distinct abnormalities they had.")
    assert unsupported_question("Patients with high lactate on three days in a row.")
    assert unsupported_question("Report the longest consecutive stretch of ventilation for each patient.")
    assert unsupported_question("- creatinine above 2 mg/dL\n- platelets below 100 K/uL\nWhat is the mortality for each?")


def test_the_questions_the_form_can_say_are_still_asked(frame):
    from question.query_spec import unsupported_question

    assert not unsupported_question(bank.Q_DETERIORATION)
    assert not unsupported_question(bank.Q_INSTABILITY_RECOVERY)
    assert not unsupported_question(bank.Q_VENT_SURVIVOR_SHARE)
    assert not unsupported_question("Among patients aged 65 or older, what is the mortality rate by diagnosis category?")


# --- a run of consecutive ICU days, and a recovery after it ---------------------------------------------------------------


def _q5_as_written_by_the_model(**overrides):
    base = dict(
        cohort=[C(column="lowest_map_mmhg", op="<", value="65"), C(column="vasopressor_use", op="=", value="1")],
        group_by=["primary_diagnosis_category"],
        recovery=Recovery(conditions=[C(column="lowest_map_mmhg", op=">=", value="65"), C(column="vasopressor_use", op="=", value="0")], min_days=2),
        measures=[M(kind="count_patients", label="qualifying_patients"), M(kind="recovery_rate", label="recovery_rate"),
                  M(kind="mean_days_to_recovery", label="avg_days_to_recovery"),
                  M(kind="percent_among_recovered", conditions=DEATH, label="mortality_recovered"),
                  M(kind="percent_among_not_recovered", conditions=DEATH, label="mortality_not_recovered")],
        min_patients=3, order="desc")
    base.update(overrides)
    return Spec(**base)


from question.query_spec import Recovery  # noqa: E402


def test_the_q5_form_compiles_to_the_same_numbers_as_independent_pandas(frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    spec = _hinted(_q5_as_written_by_the_model(), bank.Q_INSTABILITY_RECOVERY, frame)
    assert spec.consecutive is not None and spec.consecutive.min_days == 2 and spec.cohort == []  # the same-day pair became the run
    assert spec.recovery.min_days == 2 and spec.order_by == "recovery_rate"  # ranked by the second measure, as asked
    compiled = compile_spec(spec, frame)
    assert validate_sql(compiled.sql)["valid"] and analytical_problem(bank.Q_INSTABILITY_RECOVERY, compiled.sql) is None
    truth = bank.t_instability_recovery(frame)
    group = ("primary_diagnosis_category",)
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, group, True), (sql["rows"], truth)
    assert frames_equal(run_spec_pandas(spec, frame), truth, group, True)
    rows = {r["primary_diagnosis_category"]: r for r in sql["rows"]}
    assert list(rows) == ["Cardiac", "Sepsis"]  # Respiratory failure (2) and Trauma (1) are under the minimum
    assert compiled.columns[:2] == ["primary_diagnosis_category", "qualifying_patients"] and compiled.columns[2] == "recovery_rate"
    names = dict(zip(["n", "rate", "days", "died_recovered", "died_not"], compiled.columns[1:]))
    cardiac, sepsis = rows["Cardiac"], rows["Sepsis"]
    assert cardiac[names["n"]] == 3 and abs(cardiac[names["rate"]] - 100 / 3) < 1e-9
    assert cardiac[names["days"]] == 2.0 and cardiac[names["died_recovered"]] == 100.0 and cardiac[names["died_not"]] == 50.0
    assert sepsis[names["rate"]] == 0.0 and sepsis[names["days"]] is None and sepsis[names["died_not"]] == 0.0


def test_a_run_the_question_never_states_is_cleared_not_run(frame):
    # consecutive days the question never states are the model filling every field: cleared, the rest of the form stands
    hinted = _hinted(Spec(consecutive=Consecutive(conditions=[C(column="lowest_map_mmhg", op="<", value="65")], min_days=2),
                          measures=[M(kind="count_patients", label="n")]), "How many patients are there?", frame)
    assert hinted.consecutive is None and hinted.recovery is None
    with pytest.raises(DoesNotFit):  # a recovery measure with no recovery conditions
        _hinted(_q5_as_written_by_the_model(recovery=None), bank.Q_INSTABILITY_RECOVERY, frame)
    with pytest.raises(DoesNotFit):  # a recovery the question does not define
        _hinted(_q5_as_written_by_the_model(), bank.Q_INSTABILITY_RATE.split(" Group patients")[0] + ". Count the patients.", frame)


def test_the_number_of_days_in_a_run_is_the_questions_not_the_models(frame):
    spec = _hinted(_q5_as_written_by_the_model(consecutive=Consecutive(
        conditions=[C(column="lowest_map_mmhg", op="<", value="65"), C(column="vasopressor_use", op="=", value="1")], min_days=3), cohort=[]),
        bank.Q_INSTABILITY_RECOVERY, frame)
    assert spec.consecutive.min_days == 2


def test_a_run_needs_unbroken_days_and_a_recovery_must_start_after_the_first_unstable_day():
    from question.query_spec_pandas import run_spec_pandas

    rows = []  # patient, day, map, vasopressor
    plan = {
        "broken": [(1, 60, 1), (2, 60, 1), (3, 90, 0), (4, 60, 1), (5, 60, 1)],       # two runs of two: qualifies
        "gap": [(1, 60, 1), (2, 90, 0), (3, 60, 1), (4, 90, 0)],                         # never two in a row: out
        "calm_first": [(1, 90, 0), (2, 90, 0), (3, 60, 1), (4, 60, 1), (5, 60, 1)],      # stable days BEFORE the run: not recovered
        "recovers": [(1, 60, 1), (2, 60, 1), (3, 90, 0), (4, 90, 0)],                    # recovers, run starts on day 3
        "one_calm_day": [(1, 60, 1), (2, 60, 1), (3, 90, 0), (4, 60, 1)],                # only one calm day: not recovered
    }
    for patient, days in plan.items():
        for day, map_value, pressor in days:
            rows.append({"patient_id": patient, "icu_day": day, "lowest_map_mmhg": map_value, "vasopressor_use": pressor,
                         "in_hospital_death": 1 if patient == "recovers" else 0, "sex": "F"})
    frame = pd.DataFrame(rows)
    spec = Spec(consecutive=Consecutive(conditions=[C(column="lowest_map_mmhg", op="<", value="65"), C(column="vasopressor_use", op="=", value="1")], min_days=2),
                recovery=Recovery(conditions=[C(column="lowest_map_mmhg", op=">=", value="65"), C(column="vasopressor_use", op="=", value="0")], min_days=2),
                group_by=["sex"], measures=[M(kind="count_patients", label="n"), M(kind="recovery_rate", label="rate"),
                                            M(kind="mean_days_to_recovery", label="days")])
    sql = run_sql_on(frame, compile_spec(spec, frame).sql)["rows"][0]
    pandas_row = run_spec_pandas(spec, frame).iloc[0]
    for row in (sql, pandas_row):  # broken, calm_first, recovers, one_calm_day qualify ('gap' does not); only 'recovers' recovered
        assert float(row["n"]) == 4.0 and float(row["rate"]) == 25.0 and float(row["days"]) == 2.0


def test_the_rank_follows_the_measure_the_question_names():
    from question.query_spec import apply_question_hints

    frame = read_data()
    question = ("Among patients aged 65 or older, group patients by sex and calculate the patient count and the mortality rate. "
                "Rank them by mortality rate in descending order.")
    spec = Spec(cohort=[C(column="age_years", op=">=", value="65")], group_by=["sex"], order="desc",
                measures=[M(kind="count_patients", label="n"), pct("mortality_rate", DEATH)])
    out = apply_question_hints(spec, question, frame)
    assert out.order_by == "mortality_rate"
    sql = compile_spec(out, frame).sql
    assert "ORDER BY mortality_rate DESC" in sql
    # asked to rank by the first measure: nothing to say
    out = apply_question_hints(spec, question.replace("mortality rate in descending", "patient count in descending"), frame)
    assert out.order_by == ""


# --- log noise -------------------------------------------------------------------------------------------------------


def test_the_per_dataset_form_dumps_without_serializer_warnings(frame):
    import warnings

    from question.query_spec import spec_model_for

    form = spec_model_for(frame.columns)
    spec = form.model_validate({"cohort": [{"column": "age_years", "op": ">=", "value": "65"}], "group_by": ["sex"],
                                "measures": [{"kind": "count_patients", "column": None}]})
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert '"age_years"' in spec.model_dump_json()
        assert spec.model_dump()["group_by"] == ["sex"]
    changed = spec.model_copy(update={"cohort": [C(column="age_years", op=">=", value="65")]})  # a plain Condition inside it
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        changed.model_dump_json()


# --- the model's own habits: the same conditions twice, conditions on the group column, level conditions for a change -----

_RUN_CONDITIONS = [C(column="lowest_map_mmhg", op="<", value="65"), C(column="vasopressor_use", op="=", value="1")]


def test_a_run_whose_conditions_are_also_written_in_the_cohort_is_not_refused_and_matches_pandas(frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    spec = _q5_as_written_by_the_model(consecutive=Consecutive(conditions=list(_RUN_CONDITIONS), min_days=2),
                                       cohort=list(_RUN_CONDITIONS))  # the model wrote the pair twice
    hinted = _hinted(spec, bank.Q_INSTABILITY_RECOVERY, frame)
    assert hinted.cohort == [] and hinted.consecutive.min_days == 2  # the copy in the cohort is dropped
    compiled = compile_spec(hinted, frame)
    truth = bank.t_instability_recovery(frame)
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    group = ("primary_diagnosis_category",)
    assert frames_equal(result_frame(sql), truth, group, True)
    assert frames_equal(run_spec_pandas(hinted, frame), truth, group, True)
    rows = {r["primary_diagnosis_category"]: r for r in sql["rows"]}
    assert list(rows) == ["Cardiac", "Sepsis"]
    names = dict(zip(["n", "rate", "days", "died_recovered", "died_not"], compiled.columns[1:]))
    cardiac, sepsis = rows["Cardiac"], rows["Sepsis"]
    assert cardiac[names["n"]] == 3 and abs(cardiac[names["rate"]] - 100 / 3) < 1e-9 and cardiac[names["days"]] == 2.0
    assert cardiac[names["died_recovered"]] == 100.0 and cardiac[names["died_not"]] == 50.0
    assert sepsis[names["rate"]] == 0.0 and sepsis[names["died_not"]] == 0.0


def test_a_daily_cohort_condition_on_a_column_the_run_uses_is_the_same_words_whatever_its_value(frame):
    other = _q5_as_written_by_the_model(
        consecutive=Consecutive(conditions=list(_RUN_CONDITIONS), min_days=2),
        cohort=[C(column="lowest_map_mmhg", op="<", value="60"), C(column="vasopressor_use", op="=", value="1")])
    hinted = _hinted(other, bank.Q_INSTABILITY_RECOVERY, frame)
    assert hinted.cohort == [] and [x.value for x in hinted.consecutive.conditions] == ["65", "1"]  # the run defines it


def test_a_daily_cohort_condition_about_something_else_is_still_refused(frame):
    other = _q5_as_written_by_the_model(
        consecutive=Consecutive(conditions=list(_RUN_CONDITIONS), min_days=2),
        cohort=[C(column="mechanical_ventilation", op="=", value="1")])
    with pytest.raises(DoesNotFit):
        _hinted(other, bank.Q_INSTABILITY_RECOVERY, frame)


def test_among_recovered_patients_is_not_read_as_a_cohort_the_form_forgot(frame):
    spec = _q5_as_written_by_the_model(
        cohort=[],
        consecutive=Consecutive(conditions=list(_RUN_CONDITIONS), min_days=2),
        measures=[M(kind="count_patients", label="qualifying_patients"), M(kind="recovery_rate", label="recovery_rate"),
                  M(kind="mean_days_to_recovery", label="avg_days_to_recovery")])  # no measure carries a condition
    hinted = _hinted(spec, bank.Q_INSTABILITY_RECOVERY, frame)  # "among recovered patients" must not raise
    assert compile_spec(hinted, frame).columns[0] == "primary_diagnosis_category"


def test_a_recovery_measure_keeps_its_name_and_the_sql_guards_leave_the_compiled_query_alone(frame):
    spec = _hinted(_q5_as_written_by_the_model(), bank.Q_INSTABILITY_RECOVERY, frame)
    compiled = compile_spec(spec, frame)
    assert "mortality_recovered" in compiled.columns and "mortality_not_recovered" in compiled.columns
    assert "recuperat" not in compiled.sql.lower() and not any("recuperat" in x for x in compiled.columns)
    assert analytical_problem(bank.Q_INSTABILITY_RECOVERY, compiled.sql) is None  # "recovered" is not "coverage"
    assert validate_sql(compiled.sql)["valid"]


def _share_spec(**overrides):
    base = dict(
        cohort=[], group_by=["icu_discharge_location"],
        measures=[M(kind="share_of_subset", label="share_pct",
                    conditions=[C(column="in_hospital_death", op="=", value="0"),
                                C(column="icu_discharge_location", op="=", value="Home"),  # the model listed the groups
                                C(column="icu_discharge_location", op="=", value="Hospice")])])
    base.update(overrides)
    return Spec(**base)


def test_a_share_whose_model_put_conditions_on_the_group_column_still_compiles_to_the_reference(frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    spec = _hinted(_share_spec(), bank.Q_VENT_SURVIVOR_SHARE, frame)
    assert [(x.column, x.op, x.value) for x in spec.cohort] == [("mechanical_ventilation", "=", "1")]  # filled from the wording
    assert [(x.column, x.op, x.value) for x in spec.measures[0].conditions] == [("in_hospital_death", "=", "0")]
    compiled = compile_spec(spec, frame)
    truth = bank.t_vent_survivor_share(frame)
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, ("icu_discharge_location",), False)
    assert frames_equal(run_spec_pandas(spec, frame), truth, ("icu_discharge_location",), False)
    by_location = {r["icu_discharge_location"]: round(float(r["share_pct"]), 2) for r in sql["rows"]}
    assert by_location == {"Home": 50.0, "Inpatient rehabilitation": 14.71, "Skilled nursing facility": 14.71,
                           "Another acute care hospital": 8.82, "Long-term acute care hospital": 8.82, "Hospice": 2.94}
    assert abs(sum(by_location.values()) - 100.0) < 0.05 and "Death" not in by_location


def test_a_share_with_the_subset_left_out_or_inverted_is_filled_from_the_wording(frame):
    left_out = _share_spec(measures=[M(kind="share_of_subset", label="share_pct", conditions=[
        C(column="icu_discharge_location", op="=", value="Home")])])
    inverted = _share_spec(measures=[M(kind="share_of_subset", label="share_pct", conditions=[
        C(column="in_hospital_death", op="=", value="1")])])
    truth = bank.t_vent_survivor_share(frame)
    for spec in (left_out, inverted):
        hinted = _hinted(spec, bank.Q_VENT_SURVIVOR_SHARE, frame)
        assert [(x.column, x.value) for x in hinted.measures[0].conditions] == [("in_hospital_death", "0")]
        sql = run_sql(compile_spec(hinted, frame).sql)
        assert sql["status"] == "success" and len(sql["rows"]) == len(truth)


def test_a_share_question_that_asks_about_deaths_does_not_get_survivors_forced_on_it(frame):
    question = ("Among patients who received mechanical ventilation at least once during their ICU stay, calculate the "
                "percentage of patients who died, discharged to each discharge location.")
    spec = _hinted(_share_spec(measures=[M(kind="share_of_subset", label="share_pct",
                                           conditions=[C(column="in_hospital_death", op="=", value="1")])]), question, frame)
    assert [(x.column, x.value) for x in spec.measures[0].conditions] == [("in_hospital_death", "1")]


def _gemma_q2_spec(**overrides):
    """What a small model writes for the deterioration question: the stay limit as '> 3', the two changes turned into
    level conditions (on systolic BP, not MAP) with the sizes as values, no bands, no comparison, fits set to false."""
    base = dict(
        fits=False,
        cohort=[C(column="icu_length_of_stay_days", op=">", value="3"),
                C(column="lowest_systolic_bp_mmhg", op=">=", value="10"),
                C(column="highest_creatinine_mg_dl", op=">=", value="0.3")],
        group_by=[], compare_to_rest=False,
        measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                  M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa"),
                  M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                  M(kind="percent_patients", conditions=[C(column="mechanical_ventilation", op="=", value="1")], label="pct_ventilated")])
    base.update(overrides)
    return Spec(**base)


def test_a_gemma_style_q2_form_is_taken_by_the_form_route_and_equals_the_reference(frame):
    from question.query_spec import model_gave_up
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    spec = _gemma_q2_spec()
    # every way the pipeline could have refused it: the model's own fits = false (with and without the question) ...
    assert not model_gave_up(spec, bank.Q_DETERIORATION)
    assert not model_gave_up(spec.model_copy(update={"changes": [Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="fall", at_least=10)]}))
    # ... and the form being cut before the model is asked
    from question.query_spec import unsupported_question
    from question.understanding import needs_understanding

    assert not unsupported_question(bank.Q_DETERIORATION) and needs_understanding(bank.Q_DETERIORATION)
    hinted = _hinted(spec, bank.Q_DETERIORATION, frame)
    assert [(x.column, x.op, x.value) for x in hinted.cohort] == [("icu_length_of_stay_days", ">=", "3")]  # '> 3' corrected, invented levels dropped
    assert hinted.compare_to_rest is True and [x.column for x in hinted.changes] == ["lowest_map_mmhg", "highest_creatinine_mg_dl"]
    compiled = compile_spec(hinted, frame)
    truth = bank.t_deterioration(frame)
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, ("comparison_group", "age_group"), False)
    assert frames_equal(run_spec_pandas(hinted, frame), truth, ("comparison_group", "age_group"), False)
    expected = {  # (patients, mortality %, avg SOFA, avg ICU stay, ventilated %)
        ("under 40", "Did not meet both"): (5, 0.0, 7.40, 4.40, 20.0),
        ("40\u201364", "Did not meet both"): (33, 6.06, 6.21, 5.15, 45.45),
        ("65 or older", "Did not meet both"): (27, 18.52, 6.33, 6.07, 37.04),
        ("65 or older", "Met both"): (1, 100.0, 7.0, 3.0, 100.0)}
    got = {(r["age_group"], r["comparison_group"]): (int(r["patient_count"]), round(float(r["mortality_rate"]), 2),
                                                     round(float(r["avg_admission_sofa_score"]), 2), round(float(r["avg_icu_length_of_stay"]), 2),
                                                     round(float(r["pct_mechanical_ventilation"]), 2)) for r in sql["rows"]}
    assert got == expected
    assert analytical_problem(bank.Q_DETERIORATION, compiled.sql) is None


def test_a_form_that_says_it_does_not_fit_is_ignored_when_the_wording_is_one_it_handles(monkeypatch):
    from question.query_spec import form_handles_wording, model_gave_up

    for question in (bank.Q_DETERIORATION, bank.Q_INSTABILITY_RECOVERY, bank.Q_VENT_SURVIVOR_SHARE):
        assert form_handles_wording(question) and not model_gave_up(Spec(fits=False), question)
    assert model_gave_up(Spec(fits=False), "Is age correlated with creatinine?")  # nothing the form handles: honoured
    assert model_gave_up(Spec(fits=False)) and not model_gave_up(Spec())
    monkeypatch.setenv("SECUREQUERY_SPEC_HONOUR_FITS", "off")
    assert not model_gave_up(Spec(fits=False), "Is age correlated with creatinine?")


# --- round 4: the forms the local model wrote for Q2, Q3 part 2, Q4 and Q5 on the second rerun --------------------------

def K(column, op, value):
    return C(column=column, op=op, value=value)


_Q2_KEYS = ("comparison_group", "age_group")


def _q2_form(cohort, ventilated):
    return Spec(fits=False, cohort=cohort,
                measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                          M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                          M(kind="percent_patients", conditions=ventilated, label="pct_ventilated")])


@pytest.mark.parametrize("name,cohort,ventilated", [
    # the stay limit is also written inside the ventilation percent (the old rule dropped it from the cohort: wrong groups)
    ("limit_inside_the_percent", [K("icu_length_of_stay_days", ">=", "3")],
     [K("mechanical_ventilation", "=", "1"), K("icu_length_of_stay_days", ">=", "3")]),
    ("ventilation_also_in_the_cohort", [K("icu_length_of_stay_days", ">=", "3"), K("mechanical_ventilation", "=", "1")],
     [K("mechanical_ventilation", "=", "1")]),
    ("the_limit_written_two_ways", [K("icu_length_of_stay_days", ">=", "3")],
     [K("mechanical_ventilation", "=", "1"), K("icu_length_of_stay_days", ">", "3")]),
    ("ventilation_as_greater_than_zero", [K("icu_length_of_stay_days", ">", "3"), K("mechanical_ventilation", ">", "0")],
     [K("mechanical_ventilation", ">=", "1")]),
])
def test_the_q2_forms_that_were_refused_for_testing_one_column_two_ways_equal_the_reference(name, cohort, ventilated, frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    hinted = _hinted(_q2_form(cohort, ventilated), bank.Q_DETERIORATION, frame)
    truth = bank.t_deterioration(frame)
    sql = run_sql(compile_spec(hinted, frame).sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, _Q2_KEYS, False), name
    assert frames_equal(run_spec_pandas(hinted, frame), truth, _Q2_KEYS, False), name
    assert sorted(truth["patient_count"]) == [1.0, 5.0, 27.0, 33.0]


def test_a_cohort_and_a_percent_that_cannot_both_hold_are_still_refused_and_the_refusal_carries_the_form(frame):
    import json

    spec = Spec(cohort=[K("sex", "=", "Female")], measures=[pct("p", [K("sex", "=", "Male")])])
    with pytest.raises(DoesNotFit) as caught:
        _hinted(spec, "What percent of female patients were male?", frame)
    assert "cannot both hold" in str(caught.value) and caught.value.form is not None
    shown = json.loads(caught.value.form)
    assert shown["cohort"][0]["column"] == "sex" and shown["measures"][0]["conditions"][0]["value"] == "Male"
    assert str(caught.value).endswith("]") and "[form: " in str(caught.value)
    # only names, operators and what the question said: no data rows
    assert set(shown) <= set(Spec.model_fields)


def test_a_refusal_from_the_compiler_carries_the_form_too(frame):
    bad = Spec(measures=[M(kind="mean_patient", column="no_such_column", label="m")])
    with pytest.raises(DoesNotFit) as caught:
        compile_spec(bad, frame)
    assert caught.value.form is not None and "no_such_column" in caught.value.form


_LOCATIONS = ["Home", "Hospice", "Inpatient rehabilitation"]


def _listed_share(where):
    conditions = [K("in_hospital_death", "=", "0")]
    listed = [K("icu_discharge_location", "=", place) for place in _LOCATIONS]
    return Spec(cohort=listed if where == "cohort" else [],
                measures=[M(kind="share_of_subset", label="share_pct", conditions=conditions + (listed if where == "measure" else []))])


@pytest.mark.parametrize("where", ["measure", "cohort"])
def test_locations_listed_as_conditions_with_no_group_become_the_group_and_match_the_reference(where, frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    hinted = _hinted(_listed_share(where), bank.Q_VENT_SURVIVOR_SHARE, frame)
    assert hinted.group_by == ["icu_discharge_location"]
    assert [(x.column, x.op, x.value) for x in hinted.cohort] == [("mechanical_ventilation", "=", "1")]  # from 'received ... at least once'
    assert [(x.column, x.value) for x in hinted.measures[0].conditions] == [("in_hospital_death", "0")]
    compiled = compile_spec(hinted, frame)
    truth = bank.t_vent_survivor_share(frame)
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, ("icu_discharge_location",), False)
    assert frames_equal(run_spec_pandas(hinted, frame), truth, ("icu_discharge_location",), False)
    by_location = {r["icu_discharge_location"]: round(float(r["share_pct"]), 2) for r in sql["rows"]}
    assert by_location == {"Home": 50.0, "Inpatient rehabilitation": 14.71, "Skilled nursing facility": 14.71,
                           "Another acute care hospital": 8.82, "Long-term acute care hospital": 8.82, "Hospice": 2.94}
    assert abs(sum(by_location.values()) - 100.0) < 0.05 and "Death" not in by_location


def test_categories_listed_as_conditions_stay_a_contradiction_when_the_question_names_no_breakdown(frame):
    spec = Spec(cohort=[K("sex", "=", "Female"), K("sex", "=", "Male")], measures=[M(kind="count_patients", label="n")])
    with pytest.raises(DoesNotFit):
        _hinted(spec, "How many female and male patients are there?", frame)
    out = _hinted(Spec(cohort=[K("sex", "=", "Female"), K("sex", "=", "Male")], measures=[M(kind="count_patients", label="n")]),
                  "How many patients are there for each sex?", frame)  # 'for each sex' names the breakdown
    assert out.group_by == ["sex"] and out.cohort == []


def _gemma_q5_form(**overrides):
    """What the local model wrote for the instability question: the systolic pressure (the question says mean arterial
    pressure) for the run AND the recovery, no mortality measures, and a mean of a visit id nobody asked for."""
    systolic_run = Consecutive(conditions=[K("lowest_systolic_bp_mmhg", "<", "65"), K("vasopressor_use", "=", "1")], min_days=2)
    systolic_recovery = Recovery(conditions=[K("lowest_systolic_bp_mmhg", ">=", "65"), K("vasopressor_use", "=", "0")], min_days=2)
    base = dict(group_by=["primary_diagnosis_category"], consecutive=systolic_run, recovery=systolic_recovery,
                measures=[M(kind="count_patients", label="qualifying_patients"), M(kind="recovery_rate", label="recovery_rate"),
                          M(kind="mean_days_to_recovery", label="avg_days_to_recovery"),
                          M(kind="mean_patient", column="icu_visit_id", label="mean_patient")],
                min_patients=3, order="desc")
    base.update(overrides)
    return Spec(**base)


def test_the_q5_form_with_the_wrong_pressure_and_no_mortality_measures_is_put_right_and_equals_pandas(frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    hinted = _hinted(_gemma_q5_form(), bank.Q_INSTABILITY_RECOVERY, frame)
    assert [x.column for x in hinted.consecutive.conditions] == ["lowest_map_mmhg", "vasopressor_use"]
    assert [x.column for x in hinted.recovery.conditions] == ["lowest_map_mmhg", "vasopressor_use"]
    assert [m.kind for m in hinted.measures] == ["count_patients", "recovery_rate", "mean_days_to_recovery",
                                                 "percent_among_recovered", "percent_among_not_recovered"]
    assert all(x.column == "in_hospital_death" for m in hinted.measures[3:] for x in m.conditions)
    assert not any("icu_visit_id" in (m.column or "") for m in hinted.measures)
    compiled = compile_spec(hinted, frame)
    assert "in_hospital_death" in compiled.sql and "lowest_systolic_bp_mmhg" not in compiled.sql and "icu_visit_id" not in compiled.sql
    truth = bank.t_instability_recovery(frame)
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, ("primary_diagnosis_category",), True)
    assert frames_equal(run_spec_pandas(hinted, frame), truth, ("primary_diagnosis_category",), True)
    rows = {r["primary_diagnosis_category"]: r for r in sql["rows"]}
    names = dict(zip(["n", "rate", "days", "died_recovered", "died_not"], compiled.columns[1:]))
    assert list(rows) == ["Cardiac", "Sepsis"]
    cardiac, sepsis = rows["Cardiac"], rows["Sepsis"]
    assert cardiac[names["n"]] == 3 and abs(cardiac[names["rate"]] - 100 / 3) < 1e-9 and cardiac[names["days"]] == 2.0
    assert cardiac[names["died_recovered"]] == 100.0 and cardiac[names["died_not"]] == 50.0
    assert sepsis[names["n"]] == 3 and sepsis[names["rate"]] == 0.0 and sepsis[names["died_not"]] == 0.0


def test_a_run_condition_on_a_flag_the_question_never_mentions_is_refused(frame):
    form = _gemma_q5_form(consecutive=Consecutive(
        conditions=[K("lowest_map_mmhg", "<", "65"), K("mechanical_ventilation", "=", "1")], min_days=2))
    with pytest.raises(DoesNotFit):
        _hinted(form, bank.Q_INSTABILITY_RECOVERY, frame)


def test_a_recovery_measure_the_question_names_with_no_recovery_in_the_form_is_refused(frame):
    form = _gemma_q5_form(recovery=None)
    with pytest.raises(DoesNotFit):
        _hinted(form, bank.Q_INSTABILITY_RECOVERY, frame)


def test_a_measure_over_an_identifier_is_dropped_in_every_shape(frame):
    spec = Spec(group_by=["sex"], measures=[M(kind="count_patients", label="n"), M(kind="mean_patient", column="patient_id", label="m")])
    out = _hinted(spec, "How many patients are there for each sex?", frame)
    assert [m.kind for m in out.measures] == ["count_patients"]


# --- a count of how many listed findings each patient met -------------------------------------------------------------


def _gemma_q4_form(**overrides):
    """The thresholds as ordinary inclusion conditions, the SOFA grouping, a first-days window on the whole form."""
    base = dict(fits=False,
                cohort=[K("admission_sofa_score", ">=", "6"), K("highest_lactate_mmol_l", ">", "4"), K("highest_creatinine_mg_dl", ">", "2")],
                group_by=["admission_sofa_score"], cohort_first_days=3,
                measures=[M(kind="count_patients", label="n"), M(kind="percent_patients", conditions=DEATH, label="mortality_rate")])
    base.update(overrides)
    return Spec(**base)


def test_the_q4_wording_is_a_form_shape_not_a_refusal_before_the_model():
    from question.query_spec import form_handles_wording, unsupported_question

    assert not unsupported_question(bank.Q_ABNORMALITY_COUNT) and form_handles_wording(bank.Q_ABNORMALITY_COUNT)
    assert unsupported_question("Group patients by the number of distinct abnormalities they had.")  # no list of thresholds
    assert unsupported_question("List every patient who had any of the following: lactate above 4, creatinine above 2.")
    assert unsupported_question("- creatinine above 2 mg/dL\n- platelets below 100 K/uL\nWhat is the mortality for each?")


def test_q4_is_read_from_the_questions_own_list_and_equals_pandas_on_both_sides(frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    hinted = _hinted(_gemma_q4_form(), bank.Q_ABNORMALITY_COUNT, frame)
    assert [(x.column, x.op, x.value) for x in hinted.criteria] == [
        ("highest_lactate_mmol_l", ">", "4"), ("highest_creatinine_mg_dl", ">", "2"), ("lowest_platelets_k_per_ul", "<", "100"),
        ("highest_total_bilirubin_mg_dl", ">", "2"), ("lowest_bicarbonate_mmol_l", "<", "18")]
    assert hinted.criteria_first_days == 3 and hinted.criteria_label == "abnormalities"
    assert [(x.column, x.op, x.value) for x in hinted.cohort] == [("admission_sofa_score", ">=", "6")]  # the thresholds left the cohort
    assert hinted.group_by == [] and hinted.cohort_first_days is None
    assert [m.kind for m in hinted.measures] == ["count_patients", "percent_patients", "mean_patient", "mean_patient",
                                                 "percent_patients", "criteria_coverage"]
    assert all(m.first_days is None for m in hinted.measures)  # the vasopressor share is over the whole stay
    compiled = compile_spec(hinted, frame)
    assert compiled.key_columns == ["abnormalities"] and compiled.columns[:2] == ["abnormalities", "patient_count"]
    assert validate_sql(compiled.sql)["valid"] and analytical_problem(bank.Q_ABNORMALITY_COUNT, compiled.sql) is None
    truth = bank.t_abnormality_count(frame)
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, ("abnormalities",), False), (sql["rows"], truth)
    assert frames_equal(run_spec_pandas(hinted, frame), truth, ("abnormalities",), False)
    rows = {int(r["abnormalities"]): r for r in sql["rows"]}
    assert sorted(rows) == [0, 1, 2]  # groups 3 to 5 are empty and not shown
    count, mortality, charlson, stay, vasopressors = compiled.columns[1:6]
    assert [rows[k][count] for k in (0, 1, 2)] == [33, 18, 4]
    assert [round(float(rows[k][mortality]), 2) for k in (0, 1, 2)] == [6.06, 16.67, 50.0]
    assert [round(float(rows[k][charlson]), 2) for k in (0, 1, 2)] == [1.70, 1.78, 2.75]
    assert [round(float(rows[k][stay]), 2) for k in (0, 1, 2)] == [3.70, 4.56, 5.00]
    assert [round(float(rows[k][vasopressors]), 2) for k in (0, 1, 2)] == [15.15, 44.44, 75.0]
    coverage = [c for c in compiled.columns if c.endswith("_coverage_pct")]
    assert [round(float(rows[0][c]), 2) for c in coverage] == [96.36, 100.0, 100.0, 83.64, 100.0]
    assert all(rows[k][c] == rows[0][c] for k in (1, 2) for c in coverage)  # one overall figure per lab


def test_a_missing_lab_is_not_met_and_not_counted_as_measured(frame):
    from question.query_spec_pandas import run_spec_pandas

    blank = frame.copy()
    blank.loc[blank["patient_id"].isin(blank["patient_id"].drop_duplicates().head(10)), "highest_lactate_mmol_l"] = float("nan")
    hinted = _hinted(_gemma_q4_form(), bank.Q_ABNORMALITY_COUNT, blank)
    sql = run_sql_on(blank, compile_spec(hinted, blank).sql)
    coverage = next(c for c in compile_spec(hinted, blank).columns if c.startswith("highest_lactate"))
    assert sql["rows"] and all(float(r[coverage]) < 100.0 for r in sql["rows"])
    twin = run_spec_pandas(hinted, blank)
    assert [round(float(x), 6) for x in twin[coverage]] == [round(float(r[coverage]), 6) for r in sql["rows"]]


def test_a_count_of_criteria_the_question_does_not_list_is_cleared_not_refused(frame):
    spec = _gemma_q4_form(cohort=[K("admission_sofa_score", ">=", "6")], group_by=[], cohort_first_days=None,
                          criteria=[K("highest_lactate_mmol_l", ">", "4"), K("highest_creatinine_mg_dl", ">", "2")],
                          criteria_first_days=3, criteria_label="abnormalities",
                          measures=[M(kind="count_patients", label="n"), M(kind="criteria_coverage", label="coverage")])
    out = _hinted(spec, "Among patients with an admission SOFA score of at least 6, what is the mortality rate?", frame)
    assert out.criteria == [] and out.criteria_first_days is None and out.criteria_label == ""
    assert [m.kind for m in out.measures] == ["count_patients"]  # the coverage of nothing went with them
    with pytest.raises(DoesNotFit):
        compile_spec(Spec(criteria=[K("highest_lactate_mmol_l", ">", "4")], measures=[M(kind="count_patients")]), frame)  # one is not a count
    with pytest.raises(DoesNotFit):
        compile_spec(Spec(criteria=[K("age_years", ">", "4"), K("highest_lactate_mmol_l", ">", "4")], measures=[M(kind="count_patients")]), frame)
    with pytest.raises(DoesNotFit):
        compile_spec(Spec(measures=[M(kind="criteria_coverage")]), frame)  # coverage of nothing


def test_the_q4_shape_is_patient_level_so_the_day_gate_does_not_matter(frame, monkeypatch):
    monkeypatch.delenv("SECUREQUERY_SPEC_DAY", raising=False)
    from question.query_spec import day_grain_enabled, unsupported_question

    assert not day_grain_enabled() and not unsupported_question(bank.Q_ABNORMALITY_COUNT)
    assert compile_spec(_hinted(_gemma_q4_form(), bank.Q_ABNORMALITY_COUNT, frame), frame).sql


def test_the_form_stays_under_the_size_cap_with_the_new_shapes():
    import json

    import tiktoken

    from question.query_spec import spec_model_for

    encoder = tiktoken.get_encoding("o200k_base")
    enum_form = len(encoder.encode(json.dumps(spec_model_for(read_data().columns).model_json_schema(), separators=(",", ":"))))
    plain = len(encoder.encode(json.dumps(Spec.model_json_schema(), separators=(",", ":"))))
    assert enum_form < 1900 and plain < enum_form, (enum_form, plain)


# --- round 5: stray fields, garbled run conditions, rank wording, the share's own group, and the Q4 window -----------------

_Q3_PART_1 = (
    "Identify all patients who received mechanical ventilation at least once during their ICU stay. Calculate the total number of "
    "ventilated days for each patient and categorize them into three groups: 1–2 days, 3–5 days, and 6 or more days. For each "
    "group, calculate the number of unique patients, in-hospital mortality rate, average hospital length of stay, average daily "
    "lowest oxygen saturation during ventilated days, and percentage of patients who also received vasopressors on at least one "
    "ventilated day.")
_RUN = [K("lowest_map_mmhg", "<", "65"), K("vasopressor_use", "=", "1")]
_RECOVERY = [K("lowest_map_mmhg", ">=", "65"), K("vasopressor_use", "=", "0")]


def test_q2_with_criteria_the_model_invented_from_the_change_words_compiles_to_the_reference(frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    form = Spec(fits=False, compare_to_rest=True, cohort=[K("icu_length_of_stay_days", ">=", "3")],
                changes=[Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="fall", at_least=10),
                         Change(column="highest_creatinine_mg_dl", from_day=1, to_day=3, direction="rise", at_least=0.3)],
                criteria=[K("lowest_systolic_bp_mmhg", "<", "100"), K("highest_creatinine_mg_dl", ">", "0.3")], criteria_first_days=3,
                criteria_label="deterioration",
                measures=[M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                          M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                          M(kind="percent_patients", conditions=[K("mechanical_ventilation", "=", "1")], label="pct_ventilated")])
    hinted = _hinted(form, bank.Q_DETERIORATION, frame)
    assert hinted.criteria == [] and hinted.criteria_first_days is None and len(hinted.changes) == 2
    truth = bank.t_deterioration(frame)
    sql = run_sql(compile_spec(hinted, frame).sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, _Q2_KEYS, False)
    assert frames_equal(run_spec_pandas(hinted, frame), truth, _Q2_KEYS, False)
    assert sorted(truth["patient_count"]) == [1.0, 5.0, 27.0, 33.0]


def _q5_form_with_stray_fields(**overrides):
    base = dict(
        fits=False, cohort=[K("lowest_systolic_bp_mmhg", "<", ">=65"), K("vasopressor_use", "=", "1")],  # the run again, garbled
        criteria=list(_RUN), criteria_first_days=2, criteria_label="instability",
        changes=[Change(column="lowest_map_mmhg", from_day=1, to_day=2, direction="fall", at_least=65.0)], met_label="x", rest_label="y",
        consecutive=Consecutive(conditions=list(_RUN), min_days=2), recovery=Recovery(conditions=list(_RECOVERY), min_days=2),
        group_by=["primary_diagnosis_category"], min_patients=3, order="asc", limit=5,
        measures=[M(kind="count_patients", label="qualifying_patients"), M(kind="recovery_rate", label="recovery_rate"),
                  M(kind="mean_days_to_recovery", label="avg_days_to_recovery"),
                  M(kind="percent_patients", conditions=list(_RUN), label="pct_run"), M(kind="criteria_coverage", label="coverage")])
    base.update(overrides)
    return Spec(**base)


def test_q5_with_criteria_changes_labels_and_a_garbled_cohort_compiles_to_the_reference_in_the_ranked_order(frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    hinted = _hinted(_q5_form_with_stray_fields(), bank.Q_INSTABILITY_RECOVERY, frame)
    assert hinted.criteria == [] and hinted.changes == [] and hinted.cohort == [] and hinted.limit is None
    assert (hinted.met_label, hinted.rest_label) == ("Met both", "Did not meet both")  # the labels of a comparison nobody made
    assert hinted.order == "desc" and hinted.order_by == "recovery_rate"  # 'rank ... in descending order' beats the model's asc
    truth = bank.t_instability_recovery(frame)
    sql = run_sql(compile_spec(hinted, frame).sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, ("primary_diagnosis_category",), True)
    assert frames_equal(run_spec_pandas(hinted, frame), truth, ("primary_diagnosis_category",), True)
    assert [r["primary_diagnosis_category"] for r in sql["rows"]] == ["Cardiac", "Sepsis"]


def test_a_rank_the_model_left_out_is_set_from_the_questions_wording(frame):
    hinted = _hinted(_q5_form_with_stray_fields(order=None, limit=2), bank.Q_INSTABILITY_RECOVERY, frame)
    assert hinted.order == "desc" and hinted.limit is None
    sql = run_sql(compile_spec(hinted, frame).sql)
    assert [r["primary_diagnosis_category"] for r in sql["rows"]] == ["Cardiac", "Sepsis"]


def test_a_cohort_condition_on_a_run_column_with_a_wrong_column_and_garbled_value_is_the_run_not_a_contradiction(frame):
    form = _q5_form_with_stray_fields(cohort=[K("lowest_systolic_bp_mmhg", "<", ">=65")])  # systolic, for the number 65 after 'mean arterial pressure'
    assert _hinted(form, bank.Q_INSTABILITY_RECOVERY, frame).cohort == []


def test_q3_part_1_with_a_day_number_as_a_criterion_is_not_refused_for_criteria_and_never_asked_of_the_model(frame):
    from question.query_spec import unsupported_question

    assert unsupported_question(_Q3_PART_1)  # a count of days per patient cut into bands: no model call for the form
    assert not unsupported_question(bank.Q_VENT_SURVIVOR_SHARE)
    form = Spec(fits=False, criteria=[K("icu_day", ">=", "1"), K("mechanical_ventilation", "=", "1")], criteria_first_days=3,
                measures=[M(kind="count_patients", label="n"), M(kind="criteria_coverage", label="coverage")])
    try:
        _hinted(form, _Q3_PART_1, frame)
    except DoesNotFit as exc:  # whatever else it may be refused for, it is not the criteria
        assert "criteria that the question does not list" not in str(exc)


def test_q4_measures_lose_a_window_written_as_a_day_condition_and_an_invented_rank_and_limit(frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    form = _gemma_q4_form(
        cohort=[K("admission_sofa_score", ">=", "6")], cohort_first_days=3, group_by=[], order="asc", limit=5,
        measures=[M(kind="count_patients", label="patient_count"), M(kind="percent_patients", conditions=DEATH, label="mortality_rate"),
                  M(kind="mean_patient", column="charlson_comorbidity_index", label="avg_charlson"),
                  M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                  M(kind="percent_patients", conditions=[K("vasopressor_use", "=", "1"), K("icu_day", "<=", "3")], first_days=3,
                    label="pct_vasopressor_use")])
    hinted = _hinted(form, bank.Q_ABNORMALITY_COUNT, frame)
    assert hinted.order is None and hinted.limit is None  # 'at least 6' is not a sort and 'from zero to five' is not a top 5
    compiled = compile_spec(hinted, frame)
    assert "vasopressor_use = 1 AND icu_day" not in compiled.sql and "icu_day <= 3 AND vasopressor_use" not in compiled.sql
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    assert [int(r["abnormalities"]) for r in sql["rows"]] == [0, 1, 2]  # sorted by the group key
    assert frames_equal(result_frame(sql), bank.t_abnormality_count(frame), ("abnormalities",), False)
    assert frames_equal(run_spec_pandas(hinted, frame), bank.t_abnormality_count(frame), ("abnormalities",), False)
    assert [round(float(r["pct_vasopressor_use"]), 2) for r in sql["rows"]] == [15.15, 44.44, 75.0]  # the whole stay, not three days


def test_at_least_is_a_threshold_and_not_a_request_to_sort_and_a_number_alone_is_not_a_top_n():
    from question.query_spec import _asks_for_order

    assert not _asks_for_order("Among patients with an admission SOFA score of at least 6, what is the mortality rate?")
    assert not _asks_for_order("Which fewer than at most five patients?")
    assert _asks_for_order("Which category has the most deaths?") and _asks_for_order("Rank them by mortality rate.")
    assert not _asks_for_order("Among patients whose highest creatinine rose by at least 0.3", explicit_only=True)
    assert _asks_for_order("Sort the groups by size.", explicit_only=True)


def test_a_limit_is_kept_only_for_top_n_wording(frame):
    spec = Spec(group_by=["primary_diagnosis_category"], order="desc", limit=5, measures=[pct("mortality_rate", DEATH)])
    assert _hinted(spec, "Show the mortality rate by diagnosis category, ranked, for the five groups of patients.", frame).limit is None
    kept = _hinted(spec, "Show the top 5 diagnosis categories by mortality rate.", frame)
    assert kept.limit == 5 and kept.order == "desc"
    assert _hinted(spec, "Show the 5 highest diagnosis categories by mortality rate.", frame).limit == 5


def test_the_share_of_a_subset_keeps_its_own_group_even_when_the_measure_names_the_same_column(frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    form = Spec(fits=True, group_by=["icu_discharge_location"],
                measures=[M(kind="share_of_subset", column="icu_discharge_location", label="share_pct",
                            conditions=[K("in_hospital_death", "=", "0")])])
    hinted = _hinted(form, bank.Q_VENT_SURVIVOR_SHARE, frame)
    assert hinted.group_by == ["icu_discharge_location"]
    assert [(x.column, x.value) for x in hinted.cohort] == [("mechanical_ventilation", "1")]
    truth = bank.t_vent_survivor_share(frame)
    sql = run_sql(compile_spec(hinted, frame).sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, ("icu_discharge_location",), False)
    assert frames_equal(run_spec_pandas(hinted, frame), truth, ("icu_discharge_location",), False)
    by_location = {r["icu_discharge_location"]: round(float(r["share_pct"]), 2) for r in sql["rows"]}
    assert by_location == {"Home": 50.0, "Inpatient rehabilitation": 14.71, "Skilled nursing facility": 14.71,
                           "Another acute care hospital": 8.82, "Long-term acute care hospital": 8.82, "Hospice": 2.94}


def test_a_measure_the_form_keeps_loses_the_day_condition_and_window_the_model_wrote_for_the_criteria_window(frame):
    question = ("Among patients with an admission SOFA score of at least 6, identify whether each patient experienced any of the "
                "following laboratory abnormalities during their first three ICU days:\n- Lactate greater than 4 mmol/L.\n- Creatinine "
                "greater than 2 mg/dL.\nGroup patients by the number of distinct abnormalities they experienced. For each group, report "
                "the mortality rate and the percentage requiring vasopressors.")
    form = Spec(fits=False, cohort=[K("admission_sofa_score", ">=", "6")], order="asc", limit=5, cohort_first_days=3,
                measures=[M(kind="count_patients", label="n"), M(kind="percent_patients", conditions=DEATH, label="mort"),
                          M(kind="percent_patients", conditions=[K("vasopressor_use", "=", "1"), K("icu_day", "<=", "3")],
                            first_days=3, label="pct_vaso")])
    hinted = _hinted(form, question, frame)
    assert [(x.column, x.op, x.value) for x in hinted.measures[2].conditions] == [("vasopressor_use", "=", "1")]
    assert hinted.measures[2].first_days is None and hinted.cohort_first_days is None and hinted.order is None and hinted.limit is None
    compiled = compile_spec(hinted, frame)
    assert "vasopressor_use = 1 AND icu_day" not in compiled.sql and "icu_day <= 3 AND vasopressor_use" not in compiled.sql
    assert run_sql(compiled.sql)["status"] == "success"


# --- round 6: the Q2 forms the local model wrote on the third rerun (measures left out, labels both a column, the stay
# limit inside the ventilation percent, `> 3`, an invented sort) ------------------------------------------------------

_Q2_CHANGES = [Change(column="lowest_map_mmhg", from_day=1, to_day=3, direction="fall", at_least=10),
               Change(column="highest_creatinine_mg_dl", from_day=1, to_day=3, direction="rise", at_least=0.3)]


def _q2_writer_form_without_mortality_and_ventilation():
    return Spec(fits=False, cohort=[K("icu_length_of_stay_days", ">", "3")], compare_to_rest=True, changes=list(_Q2_CHANGES),
                measures=[M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                          M(kind="count_patients", label="patients")])


def _q2_checker_form_with_both_labels_a_column():
    return Spec(fits=False, cohort=[K("icu_length_of_stay_days", ">", "3")], compare_to_rest=True, changes=list(_Q2_CHANGES),
                met_label="in_hospital_death", rest_label="in_hospital_death", order="asc",
                measures=[M(kind="percent_patients", conditions=list(DEATH), label="in_hospital_death"),
                          M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                          M(kind="percent_patients", column="icu_length_of_stay_days", label="pct_ventilated",
                            conditions=[K("mechanical_ventilation", "=", "1"), K("icu_length_of_stay_days", ">=", "3")])])


def _q2_ventilation_percent_is_only_the_stay_limit():
    # the percent's only condition is the stay limit the cohort also has: the old rule dropped it from the cohort (100 patients)
    return Spec(fits=False, cohort=[K("icu_length_of_stay_days", ">=", "3")], compare_to_rest=True, changes=list(_Q2_CHANGES),
                measures=[M(kind="percent_patients", conditions=list(DEATH), label="mortality_rate"),
                          M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                          M(kind="percent_patients", column="mechanical_ventilation", label="pct_ventilated",
                            conditions=[K("icu_length_of_stay_days", ">=", "3")])])


@pytest.mark.parametrize("make", [_q2_writer_form_without_mortality_and_ventilation, _q2_checker_form_with_both_labels_a_column,
                                  _q2_ventilation_percent_is_only_the_stay_limit])
def test_the_q2_forms_of_the_third_rerun_compile_to_the_reference(make, frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    hinted = _hinted(make(), bank.Q_DETERIORATION, frame)
    assert [(x.column, x.op, x.value) for x in hinted.cohort] == [("icu_length_of_stay_days", ">=", "3")]
    assert hinted.order is None and hinted.limit is None
    assert [m.label for m in hinted.measures] == ["mortality_rate", "avg_admission_sofa_score", "avg_icu_length_of_stay",
                                                  "pct_mechanical_ventilation"]
    assert (hinted.met_label, hinted.rest_label) == ("Met both", "Did not meet both")
    compiled = compile_spec(hinted, frame)
    assert "in_hospital_death_2" not in compiled.sql and "mortality_rate" in compiled.sql
    truth = bank.t_deterioration(frame)
    out = run_sql(compiled.sql)
    assert out["status"] == "success", out
    assert frames_equal(result_frame(out), truth, _Q2_KEYS, False)
    assert frames_equal(run_spec_pandas(hinted, frame), truth, _Q2_KEYS, False)
    assert sorted(truth["patient_count"]) == [1.0, 5.0, 27.0, 33.0]  # 66 patients: the stay limit is applied


def test_comparison_labels_come_from_the_wording_whatever_the_model_wrote(frame):
    # equal, a column name, empty, or perfectly good model labels: the question's words name the two groups
    for met, rest in (("x", "x"), ("in_hospital_death", "Not met"), ("Met", "icu_length_of_stay_days"), ("", ""),
                      ("Deteriorated", "Stable"), ("deterioration_group", "non_deterioration_group")):
        form = _q2_writer_form_without_mortality_and_ventilation().model_copy(update={"met_label": met, "rest_label": rest})
        out = _hinted(form, bank.Q_DETERIORATION, frame)
        assert (out.met_label, out.rest_label) == ("Met both", "Did not meet both"), (met, rest)


def test_the_label_words_follow_the_question_not_a_fixed_pair(frame):
    from question.query_spec import _labels_from_wording

    assert _labels_from_wording("compare against patients who did not meet both criteria", 2) == {"met_label": "Met both", "rest_label": "Did not meet both"}
    assert _labels_from_wording("compare against patients who did not meet either criterion", 2) == {"met_label": "Met", "rest_label": "Did not meet"}
    assert _labels_from_wording("compare with those who did not meet all three", 3) == {"met_label": "Met all", "rest_label": "Did not meet all"}
    assert _labels_from_wording("compare against those who did not meet the criterion", 1) == {"met_label": "Met", "rest_label": "Did not meet"}


def test_the_measures_are_the_models_when_the_sentence_lists_something_the_form_does_not_know(frame):
    question = bank.Q_DETERIORATION.replace("average admission SOFA score", "average widget index")
    form = _q2_writer_form_without_mortality_and_ventilation()
    out = _hinted(form, question, frame)
    assert [m.label for m in out.measures] == ["avg_sofa", "avg_los", "patients"]  # not rebuilt, nothing invented


def test_number_words_next_to_the_comparison_words_settle_the_operator(frame):
    for word, value in (("fourteen", "14"), ("eleven", "11"), ("thirty", "30"), ("three", "3")):
        question = f"Among patients who stayed in the ICU for at least {word} days, how many patients are there?"
        spec = Spec(cohort=[C(column="icu_length_of_stay_days", op=">", value=value)], measures=[M(kind="count_patients", label="n")])
        assert _hinted(spec, question, frame).cohort[0].op == ">=", word
        question = question.replace("at least", "fewer than")
        spec = spec.model_copy(update={"cohort": [C(column="icu_length_of_stay_days", op="<=", value=value)]})
        assert _hinted(spec, question, frame).cohort[0].op == "<", word


def test_a_sort_is_not_invented_for_a_change_question_because_it_says_lowest_and_highest(frame):
    form = _q2_checker_form_with_both_labels_a_column().model_copy(update={"limit": 5})
    out = _hinted(form, bank.Q_DETERIORATION, frame)
    assert out.order is None and out.limit is None


# --- round 7: the exact Gemma forms of the sixth rerun (different model labels on the two sides; a retry form with an
# operator inside the value, invented level numbers, criteria fields, both labels a column, all conditions on death = 0) ----

def _q2_round_one_writer_form_with_the_models_own_labels():
    return Spec(fits=False, cohort=[K("icu_length_of_stay_days", ">", "3")], compare_to_rest=True, changes=list(_Q2_CHANGES),
                met_label="deterioration_group", rest_label="non_deterioration_group",
                measures=[M(kind="percent_patients", conditions=list(DEATH), label="mortality"),
                          M(kind="mean_patient", column="admission_sofa_score", label="avg_sofa"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", label="avg_los"),
                          M(kind="percent_patients", conditions=[K("mechanical_ventilation", "=", "1")], label="pct_vent")])


def _q2_round_two_retry_form():
    survival = [K("in_hospital_death", "=", "0")]
    return Spec(fits=False, cohort=[K("icu_length_of_stay_days", "=", ">3"),
                                    K("lowest_systolic_bp_mmhg", "<", "80"), K("highest_creatinine_mg_dl", ">=", "1.3")],
                compare_to_rest=True, changes=list(_Q2_CHANGES), met_label="in_hospital_death", rest_label="in_hospital_death",
                criteria=[K("lowest_systolic_bp_mmhg", "<", "80")], criteria_first_days=3, criteria_label="in_hospital_death",
                order="asc",
                measures=[M(kind="percent_patients", conditions=list(survival), label="in_hospital_death"),
                          M(kind="mean_patient", column="admission_sofa_score", conditions=list(survival), label="avg_sofa"),
                          M(kind="mean_patient", column="icu_length_of_stay_days", conditions=list(survival), label="avg_los"),
                          M(kind="percent_patients", conditions=list(survival), label="pct_vent")])


@pytest.mark.parametrize("make", [_q2_round_one_writer_form_with_the_models_own_labels, _q2_round_two_retry_form,
                                  _q2_checker_form_with_both_labels_a_column])
def test_the_sixth_rerun_forms_compile_to_the_same_reference_with_the_same_group_names(make, frame):
    from question.query_spec_pandas import run_spec_pandas
    from question_bank.run import frames_equal, result_frame

    hinted = _hinted(make(), bank.Q_DETERIORATION, frame)
    assert [(x.column, x.op, x.value) for x in hinted.cohort] == [("icu_length_of_stay_days", ">=", "3")]
    assert (hinted.met_label, hinted.rest_label) == ("Met both", "Did not meet both")
    assert not hinted.criteria and hinted.order is None and hinted.limit is None
    compiled = compile_spec(hinted, frame)
    truth = bank.t_deterioration(frame)
    out = run_sql(compiled.sql)
    assert out["status"] == "success", out
    assert frames_equal(result_frame(out), truth, _Q2_KEYS, False)
    assert frames_equal(run_spec_pandas(hinted, frame), truth, _Q2_KEYS, False)
    assert sorted(truth["patient_count"]) == [1.0, 5.0, 27.0, 33.0]


def test_two_different_sets_of_model_labels_give_identical_group_names_on_both_sides(frame):
    from question.query_spec_pandas import run_spec_pandas

    labels = []
    for make in (_q2_round_one_writer_form_with_the_models_own_labels, _q2_checker_form_with_both_labels_a_column):
        frame_out = run_spec_pandas(_hinted(make(), bank.Q_DETERIORATION, frame), frame)
        group_column = next(c for c in frame_out.columns if frame_out[c].astype(str).isin(["Met both", "Did not meet both"]).any())
        labels.append(sorted(set(frame_out[group_column].astype(str))))
    assert labels[0] == labels[1] == ["Did not meet both", "Met both"]


def test_an_operator_inside_a_value_is_split_before_the_wording_settles_the_operator(frame):
    out = _hinted(_q2_round_two_retry_form(), bank.Q_DETERIORATION, frame)
    assert [(x.column, x.op, x.value) for x in out.cohort] == [("icu_length_of_stay_days", ">=", "3")]


def test_invented_level_numbers_next_to_a_change_are_dropped_not_refused_but_a_wrong_number_on_a_named_column_still_is(frame):
    out = _hinted(_q2_round_two_retry_form(), bank.Q_DETERIORATION, frame)  # 80 and 1.3 are not in the question: dropped
    assert all(x.column not in {"lowest_systolic_bp_mmhg", "highest_creatinine_mg_dl"} for x in out.cohort)
    wrong = _q2_writer_form_without_mortality_and_ventilation().model_copy(update={"cohort": [K("icu_length_of_stay_days", ">=", "7")]})
    with pytest.raises(DoesNotFit):
        _hinted(wrong, bank.Q_DETERIORATION, frame)


def test_measures_with_conditions_on_death_equal_zero_are_rebuilt_from_the_sentence(frame):
    out = _hinted(_q2_round_two_retry_form(), bank.Q_DETERIORATION, frame)
    assert [m.label for m in out.measures] == ["mortality_rate", "avg_admission_sofa_score", "avg_icu_length_of_stay",
                                               "pct_mechanical_ventilation"]
    assert out.measures[0].conditions[0].column == "in_hospital_death" and out.measures[0].conditions[0].value == "1"


def test_a_long_title_is_cut_at_a_word_boundary():
    from question.query_spec import _clip_title

    long = "Mortality and Recovery by Diagnosis Category After Hypotension and Vasopressor Use in the ICU Cohort"
    clipped = _clip_title(long)
    assert len(clipped) <= 80 and clipped.endswith("…")
    assert clipped[:-1] in long and long[len(clipped) - 1] == " "  # the cut fell on a space
    assert _clip_title("Short title") == "Short title" and _clip_title(None) == ""
