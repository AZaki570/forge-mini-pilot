"""Every recipe skeleton must run on the synthetic data, and each cue set must pick its own recipe."""
import re
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from question import recipes
from sql_agent.validator import validate_sql

DATA = Path(__file__).resolve().parents[2] / "data" / "icu_synthetic_patient_days.csv"

FILL = {
    "entity": "patient_id", "day": "icu_day",
    "age": "age_years", "death": "in_hospital_death", "los": "icu_length_of_stay_days",
    "hosp_los": "hospital_length_of_stay_days", "score": "admission_sofa_score",
    "x": "lowest_map_mmhg", "y": "highest_creatinine_mg_dl", "vent": "mechanical_ventilation",
    "flag": "mechanical_ventilation", "other": "vasopressor_use", "daily": "lowest_spo2_pct",
    "lactate": "highest_lactate_mmol_l", "platelets": "lowest_platelets_k_per_ul", "vaso": "vasopressor_use",
    "charlson": "charlson_comorbidity_index", "map": "lowest_map_mmhg", "dx": "primary_diagnosis_category",
    "category": "primary_diagnosis_category", "location": "icu_discharge_location", "pf": "lowest_pao2_fio2_ratio", "a": "mechanical_ventilation", "b": "vasopressor_use",
}

OVERRIDES = {"first_to_last_change": {"x": "highest_creatinine_mg_dl"}}

CASES = [(r.name, side) for r in recipes.RECIPES for side in ("writer_sql", "checker_sql")]


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    connection.register("frame", pd.read_csv(DATA))
    connection.execute("CREATE TABLE patients AS SELECT * FROM frame")
    return connection


def filled(name: str, side: str) -> str:
    recipe = next(r for r in recipes.RECIPES if r.name == name)
    sql = getattr(recipe, side)
    fill = {**FILL, **OVERRIDES.get(name, {})}
    sql = re.sub(r"<(\w+)>", lambda m: fill[m.group(1)], sql)
    assert "<" not in sql.replace("<=", "").replace("< ", "").replace("<>", ""), "an unfilled placeholder is left"
    return sql


@pytest.mark.parametrize("name,side", CASES)
def test_skeleton_runs_and_percentages_stay_within_0_to_100(con, name, side):
    sql = filled(name, side)
    frame = con.execute(sql).df()
    assert len(frame.columns) >= {"flag_days_threshold": 1, "histogram_bins": 2}.get(name, 3)
    for column in frame.columns:
        if re.search(r"pct|percent|rate|coverage|mortality|death_pct|recovery", column, re.I):
            values = frame[column].dropna()
            assert ((values >= 0) & (values <= 100)).all(), f"{column} leaves 0..100: {values.tolist()}"


@pytest.mark.parametrize("name,side", CASES)
def test_skeleton_passes_the_validator(name, side):
    result = validate_sql(filled(name, side))
    assert result["valid"], result


@pytest.mark.parametrize("name", [r.name for r in recipes.RECIPES])
def test_main_recipes_return_rows_on_this_data(con, name):
    # The long-run recipes may legitimately find nobody in 413 rows, so they only need to execute (done above).
    if name in {"consecutive_days", "first_to_last_change"}:
        pytest.skip("cohort may be empty on the synthetic data")
    for side in ("writer_sql", "checker_sql"):
        assert len(con.execute(filled(name, side)).df()) >= 1


Q1 = ("Among ICU patients aged 65 or older with an admission SOFA score of at least 8, identify patients who received "
      "mechanical ventilation and vasopressors on the same day within their first three ICU days. Group these patients "
      "by their primary diagnosis category and compare their in-hospital mortality rate, average ICU length of stay, "
      "average Charlson Comorbidity Index, and percentage of patients who experienced severe oxygenation impairment "
      "(PaO2/FiO2 ratio below 100) at any point during their ICU stay. Additionally, calculate the average change in "
      "serum creatinine between the first and last ICU days for each diagnosis category. Only include categories with "
      "at least five qualifying patients, and rank them by mortality rate in descending order.")
Q2 = ("Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial pressure "
      "decreased by at least 10 mmHg and whose highest creatinine increased by at least 0.3 mg/dL between ICU day 1 and "
      "day 3. Compare these patients against patients who did not meet both deterioration criteria. For each group, "
      "calculate the in-hospital mortality rate, average admission SOFA score, average ICU length of stay, and "
      "percentage of patients who required mechanical ventilation at any point during their stay. Further stratify "
      "the results by age groups: under 40, 40–64, and 65 or older.")
Q3 = ("Identify all patients who received mechanical ventilation at least once during their ICU stay. Calculate the "
      "total number of ventilated days for each patient and categorize them into three groups: 1–2 days, 3–5 days, and "
      "6 or more days. For each group, calculate the number of unique patients, in-hospital mortality rate, average "
      "hospital length of stay, average daily lowest oxygen saturation during ventilated days, and percentage of "
      "patients who also received vasopressors on at least one ventilated day.")
Q4 = ("Among patients with an admission SOFA score of at least 6, identify whether each patient experienced any of the "
      "following laboratory abnormalities during their first three ICU days: Lactate greater than 4 mmol/L. Creatinine "
      "greater than 2 mg/dL. Platelet count below 100 K/µL. Group patients by the number of distinct abnormalities "
      "they experienced, from zero to five. Report measurement coverage for each laboratory variable separately, and "
      "do not classify missing measurements as normal results.")
Q5 = ("Identify patients who experienced at least two consecutive ICU days during which their lowest mean arterial "
      "pressure was below 65 mmHg and they received vasopressors on both days. For each qualifying patient, determine "
      "the first day of instability, the longest consecutive period of instability, and whether they subsequently "
      "recovered, defined as maintaining a lowest mean arterial pressure of at least 65 mmHg without vasopressors for "
      "two consecutive ICU days. Group patients by primary diagnosis category and rank them by recovery rate.")


Q6 = ("Among patients who received mechanical ventilation at least once during their ICU stay, calculate the percentage "
      "of surviving patients discharged to each discharge location.")

QUESTION_TO_RECIPE = [
    (Q1, "first_to_last_change"), (Q2, "change_between_days"), (Q3, "days_count_groups"),
    (Q4, "abnormality_count"), (Q5, "consecutive_days"), (Q6, "share_among_subset"),
    ("How many patients were on mechanical ventilation for more than two ICU days?", "flag_days_threshold"),
    ("Show the age distribution of the patients as a histogram with age bins of 10 years.", "histogram_bins"),
]


@pytest.mark.parametrize("question,expected", QUESTION_TO_RECIPE)
def test_each_user_question_gets_its_own_recipe_first(question, expected):
    found = recipes.matching(question)
    assert found and found[0].name == expected, [r.name for r in found]
    assert len(found) <= 2


@pytest.mark.parametrize("question", [
    "What is the average age for each sex?",
    "What percentage of patients died?",
    "Average ICU length of stay by diagnosis category",
])
def test_plain_questions_get_no_recipe(question):
    assert recipes.matching(question) == []
    assert recipes.writer_text(question) == "" and recipes.checker_text(question) == ""


def test_writer_and_checker_get_different_wording():
    assert recipes.writer_text(Q2) != recipes.checker_text(Q2)
    assert "Pattern" in recipes.writer_text(Q2) and "Pattern" in recipes.checker_text(Q2)


@pytest.mark.parametrize("name,side", CASES)
def test_each_skeleton_passes_the_grain_guards_for_its_own_question(name, side):
    from llm_checker.agent import analytical_problem

    question = next(q for q, recipe_name in QUESTION_TO_RECIPE if recipe_name == name)
    assert analytical_problem(question, filled(name, side)) is None


@pytest.mark.parametrize("side", ["writer_sql", "checker_sql"])
def test_share_among_subset_adds_up_to_100_and_only_counts_ventilated_survivors(con, side):
    frame = con.execute(filled("share_among_subset", side)).df()
    assert abs(frame["share_pct"].sum() - 100.0) < 1e-6
    expected = con.execute(
        "SELECT COUNT(*) FROM (SELECT patient_id, MAX(in_hospital_death) d, SUM(mechanical_ventilation) v "
        "FROM patients GROUP BY patient_id) WHERE v > 0 AND d = 0").fetchone()[0]
    count_column = "patients" if "patients" in frame.columns else "n"
    assert int(frame[count_column].sum()) == expected
    assert "Death" not in set(frame.iloc[:, 0])


# --- the same skeletons, localised from another dataset's dictionary roles -------------------------------------------------
def test_localise_fills_placeholders_from_the_active_dictionary_and_runs():
    import duckdb
    pytest.importorskip("backend.generalization")  # development suite, not in the repository
    from backend.generalization import harness
    from question.recipes import RECIPES, localise

    frame, dictionary = harness.mount("mimic_daily")
    with harness.active(frame, dictionary):
        con = duckdb.connect()
        con.register("patients", frame)
        for r in RECIPES:
            for text in (r.writer_sql, r.checker_sql):
                out = localise(text)
                assert "<entity>" not in out and "<day>" not in out
                assert not re.search(r"\bpatient_id\b|\bicu_day\b", out)
        assert localise("<entity>/<day>") == "subject_id/icu_day_num"


def test_histogram_wording_matches_the_histogram_recipe():
    found = recipes.matching("Show the age distributions of the patient using an histogram with age bin as 10 years.")
    assert [r.name for r in found] == ["histogram_bins"]
