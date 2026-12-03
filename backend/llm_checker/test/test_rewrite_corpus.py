"""The automatic rewrites and the grain guards run on EVERY writer and checker SQL, so an unseen question that was answered
correctly must come out of them unchanged in meaning, and must not be rejected. This runs a corpus of correct queries
(hand-written ordinary ones, the golden corpus and every recipe skeleton) through `apply_query_rewrites`, `validate_sql` and
`analytical_problem`, and executes the original and the rewritten SQL on the synthetic data."""
import math
import re
import sys
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from llm_checker.agent import analytical_problem, apply_query_rewrites
from llm_checker.test.rewrite_corpus import NORMAL
from core.patient_summary import build_patient_summary
from sql_agent.validator import validate_sql

DATA = Path(__file__).resolve().parents[3] / "data"
FRAME = pd.read_csv(DATA / "icu_synthetic_patient_days.csv")
DICTIONARY = pd.read_csv(DATA / "data_dictionary.csv")
_summary = build_patient_summary(FRAME, DICTIONARY)
SUMMARY = getattr(_summary, "frame", _summary)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.tests import test_golden_queries as golden  # noqa: E402
from backend.tests import test_recipes as recipe_tests  # noqa: E402


def run(sql):
    connection = duckdb.connect()
    connection.register("patients", FRAME)
    connection.register("patient_summary", SUMMARY)
    return connection.execute(sql).df()


def rows(frame):
    def clean(value):
        if isinstance(value, float):
            return "nan" if math.isnan(value) else round(value, 9)
        if isinstance(value, int):
            return round(float(value), 9)
        return str(value)

    return sorted(tuple(clean(v) for v in row) for row in frame.itertuples(index=False))


def squash(sql):
    return re.sub(r"\s+", " ", sql).strip()


def final_sql(question, sql):
    rewritten, _ = apply_query_rewrites(question, sql)
    checked = validate_sql(rewritten)
    return checked["sql"] if checked.get("valid") and checked.get("sql") else rewritten


CORPUS = [(f"normal:{n}", q, s) for n, q, s in NORMAL]
CORPUS += [(f"golden:{c.id}", c.question, c.sql) for c in golden.CASES]
for _question, _recipe in recipe_tests.QUESTION_TO_RECIPE:
    for _side in ("writer_sql", "checker_sql"):
        CORPUS.append((f"recipe:{_recipe}:{_side}", _question, recipe_tests.filled(_recipe, _side)))


@pytest.mark.parametrize("name,question,sql", CORPUS, ids=[c[0] for c in CORPUS])
def test_a_correct_query_survives_the_rewrites_with_the_same_result(name, question, sql):
    after = final_sql(question, sql)
    if squash(after) == squash(sql):
        return
    assert rows(run(after)) == rows(run(sql)), f"{name}: a rewrite changed the result"
    assert list(run(after).columns) == list(run(sql).columns), f"{name}: a rewrite renamed an output column"


@pytest.mark.parametrize("name,question,sql", CORPUS, ids=[c[0] for c in CORPUS])
def test_a_correct_query_is_not_rejected_by_the_grain_guards(name, question, sql):
    assert analytical_problem(question, sql) is None, f"{name}: the guards reject a correct query"
    assert validate_sql(sql).get("valid"), f"{name}: the validator rejects a correct query"


P = "(SELECT patient_id, sex, MAX(in_hospital_death) AS died, MAX(mechanical_ventilation) AS vent FROM patients GROUP BY patient_id, sex)"
# Names that look like a rate, a share, a percent or a mortality column, but are not a 0/1 flag on a 0-to-1 scale.
ALIASED = [
    ("resp_rate_is_numeric", "What is the average respiratory rate by sex?",
     "SELECT sex, AVG(highest_resp_rate_per_min) AS avg_resp_rate FROM patients GROUP BY sex ORDER BY sex"),
    ("heart_rate_is_numeric", "What is the mean heart rate?", "SELECT AVG(highest_heart_rate_bpm) AS mean_heart_rate FROM patients"),
    ("already_x100_suffix", "What is the mortality rate?", f"SELECT AVG(died) * 100 AS mortality_rate FROM {P}"),
    ("round_x100", "What is the mortality rate by sex?", f"SELECT sex, ROUND(100.0 * AVG(died), 2) AS mortality_rate FROM {P} GROUP BY sex ORDER BY sex"),
    ("round_avg_x100", "What is the mortality rate by sex?", f"SELECT sex, ROUND(AVG(died) * 100, 1) AS mortality_rate FROM {P} GROUP BY sex ORDER BY sex"),
    ("integer_x100", "What is the mortality rate?", f"SELECT 100 * AVG(died) AS mortality_pct FROM {P}"),
    ("sum_x100_over_count", "What is the mortality rate?", f"SELECT SUM(died) * 100.0 / COUNT(*) AS mortality_rate FROM {P}"),
    ("case_100", "What is the mortality rate?", f"SELECT AVG(CASE WHEN died = 1 THEN 100.0 ELSE 0 END) AS mortality_rate FROM {P}"),
    ("rate_per_1000_days", "What is the death rate per 1000 ICU days?",
     "SELECT 1000.0 * SUM(died) / SUM(n_days) AS death_rate_per_1000_days FROM (SELECT patient_id, MAX(in_hospital_death) AS died, COUNT(*) AS n_days FROM patients GROUP BY patient_id)"),
    ("spo2_pct_is_numeric", "What is the average oxygen saturation by sex?", "SELECT sex, AVG(lowest_spo2_pct) AS spo2_pct FROM patients GROUP BY sex ORDER BY sex"),
    ("urine_rate_ratio", "What is the mean urine output per day?", "SELECT SUM(total_urine_output_ml) / COUNT(*) AS urine_rate_ml_per_day FROM patients"),
    ("share_of_a_maximum", "What is the SOFA share of the maximum score?",
     "SELECT AVG(admission_sofa_score) / 24.0 AS sofa_share FROM (SELECT DISTINCT patient_id, admission_sofa_score FROM patients)"),
    ("deaths_count", "How many deaths are there?", f"SELECT SUM(died) AS deaths FROM {P}"),
    ("mortality_named_score", "What is the mean admission SOFA score of patients who died?",
     "SELECT AVG(admission_sofa_score) AS mortality_risk_score FROM (SELECT DISTINCT patient_id, admission_sofa_score, in_hospital_death FROM patients) WHERE in_hospital_death = 1"),
    ("avg_daily_max_temp", "What is the average daily maximum temperature?", "SELECT AVG(highest_temp_c) AS avg_daily_max_temp FROM patients"),
    ("coverage_over_days", "What is the lab coverage for lactate over ICU days?",
     "SELECT 100.0 * COUNT(highest_lactate_mmol_l) / COUNT(*) AS lactate_coverage FROM patients"),
    ("coverage_avgcase_notnull", "What is the lactate measurement coverage?",
     "SELECT 100.0 * AVG(CASE WHEN highest_lactate_mmol_l IS NOT NULL THEN 1 ELSE 0 END) AS lactate_coverage_pct FROM patients"),
    ("share_of_days_over_threshold", "What share of ICU days had lactate above 4?",
     "SELECT 100.0 * AVG(CASE WHEN highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) AS high_lactate_share FROM patients"),
    ("mortality_recovered_name", "What is the mortality rate among recovered patients?", f"SELECT 100.0 * AVG(died) AS mortality_recovered FROM {P}"),
    ("survival_and_mortality", "What is the survival rate and mortality rate?",
     "SELECT 100.0 * AVG(CASE WHEN in_hospital_death = 0 THEN 1 ELSE 0 END) AS survival_rate, 100.0 * AVG(in_hospital_death) AS mortality_rate FROM (SELECT DISTINCT patient_id, in_hospital_death FROM patients)"),
    ("gap_between_rates", "What is the difference in mortality rate between sexes?",
     f"SELECT MAX(r) - MIN(r) AS mortality_rate_gap FROM (SELECT sex, 100.0 * AVG(died) AS r FROM {P} GROUP BY sex)"),
    ("lowest_spo2_per_patient", "What is the average of each patient's lowest daily SpO2?",
     "SELECT AVG(m) AS avg_lowest_spo2 FROM (SELECT patient_id, MIN(lowest_spo2_pct) AS m FROM patients GROUP BY patient_id)"),
]


@pytest.mark.parametrize("name,question,sql", ALIASED, ids=[c[0] for c in ALIASED])
def test_name_based_rewrites_and_guards_leave_unseen_aliases_alone(name, question, sql):
    after = final_sql(question, sql)
    assert rows(run(after)) == rows(run(sql)), f"{name}: a rewrite changed the result"
    assert analytical_problem(question, sql) is None, f"{name}: a guard rejects a correct query"


def test_a_fraction_named_like_a_share_is_put_on_the_zero_to_100_scale():
    """The one intended change: a bare AVG of a 0/1 flag called a rate, share or proportion is a percentage here."""
    question = "What proportion of patients died?"
    sql = f"SELECT AVG(died) AS proportion_died FROM {P}"
    assert rows(run(final_sql(question, sql)))[0][0] == pytest.approx(100.0 * rows(run(sql))[0][0], abs=1e-6)
