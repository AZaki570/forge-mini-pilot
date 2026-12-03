"""Round 3 of the validator repairs, from the reruns of the hard questions on the small local model:

1. a numbered GROUP BY that points past the select list (Q2) becomes GROUP BY ALL, and says what is wrong when it cannot;
2. a column that cannot be restored no longer stops the columns that can be (Q3), and every one that is left is named;
3. a DISTINCT step that dropped a MIN/MAX column gets it back as a per-patient aggregate (Q5);
4. a patient-level column is read through a one-row-per-patient lookup when no step can carry it (Q5);
5. every log line carries the question's tag, and two questions' tags do not mix.
"""
import io
import logging
import threading
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from sql_agent import config
from sql_agent.validator import validate_sql
from sql_agent.validator.repair import fix_group_ordinals, repair_missing_columns

DATA = Path(__file__).resolve().parents[3] / "data" / "icu_synthetic_patient_days.csv"


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    connection.register("patients", pd.read_csv(DATA))
    return connection


def rows(connection, sql):
    return connection.execute(sql).df().sort_values(by=list(connection.execute(sql).df().columns)).reset_index(drop=True)


# --- 1. numbered GROUP BY past the select list -----------------------------------------------------------------

OUT_OF_RANGE = """
WITH cohort AS (
  SELECT patient_id, age_years, icu_length_of_stay_days, in_hospital_death,
         MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map_d1
  FROM patients
  GROUP BY 1, 2, 4, 5, 6
)
SELECT age_years, COUNT(*) AS n FROM cohort GROUP BY 1
"""


def test_an_out_of_range_numbered_group_by_becomes_group_by_all_and_runs_one_row_per_patient(con):
    plain = validate_sql(OUT_OF_RANGE, repair=False)
    assert not plain["valid"] and "Unknown output column: 6" in plain["error"]

    fixed = validate_sql(OUT_OF_RANGE)
    assert fixed["valid"] and fixed["repaired"] and "GROUP BY ALL" in fixed["sql"]
    patients = pd.read_csv(DATA)["patient_id"].nunique()
    assert con.execute(fixed["sql"]).df()["n"].sum() == patients


def test_the_error_names_the_step_and_its_columns_when_it_cannot_be_repaired():
    message = validate_sql(OUT_OF_RANGE, repair=False)["error"]
    assert "GROUP BY 6 in step `cohort` is out of range" in message
    assert "the SELECT has 5 columns (patient_id, age_years, icu_length_of_stay_days, in_hospital_death, map_d1)" in message
    assert "Use GROUP BY ALL or name the columns" in message


def test_group_by_lists_that_are_in_range_or_not_plain_are_left_alone():
    in_range = "SELECT age_years, COUNT(*) AS n FROM patients GROUP BY 1"
    rollup = "SELECT age_years, sex, COUNT(*) AS n FROM patients GROUP BY ROLLUP (1, 2)"
    named = "SELECT age_years, COUNT(*) AS n FROM patients GROUP BY age_years"
    for sql in (in_range, rollup, named):
        assert fix_group_ordinals(sql) == sql


# --- 2. partial restore ----------------------------------------------------------------------------------------

SUMMARY_STEP = """WITH patient_ventilation_summary AS (
  SELECT patient_id, SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS ventilated_days
  FROM patients GROUP BY patient_id
)
"""
STUCK_LAST = SUMMARY_STEP + """SELECT CASE WHEN ventilated_days <= 2 THEN '1-2' ELSE '3+' END AS band,
  COUNT(DISTINCT patient_id) AS n, 100.0 * AVG(in_hospital_death) AS mortality,
  AVG(hospital_length_of_stay_days) AS los, AVG(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END) AS spo2
FROM patient_ventilation_summary GROUP BY 1"""
STUCK_FIRST = SUMMARY_STEP + """SELECT AVG(lowest_spo2_pct) AS spo2, CASE WHEN ventilated_days <= 2 THEN '1-2' ELSE '3+' END AS band,
  COUNT(DISTINCT patient_id) AS n, 100.0 * AVG(in_hospital_death) AS mortality,
  AVG(hospital_length_of_stay_days) AS los
FROM patient_ventilation_summary GROUP BY 2"""


@pytest.mark.parametrize("sql", [STUCK_LAST, STUCK_FIRST], ids=["stuck-column-last", "stuck-column-first"])
def test_columns_that_can_be_restored_are_restored_even_when_one_cannot(sql):
    restored_sql, result = repair_missing_columns(sql, lambda q: validate_sql(q, repair=False))
    assert not result["valid"]
    assert result["unrestored"] == ["lowest_spo2_pct"]
    summary = restored_sql.split("SELECT")[2]  # the step's own select list
    assert "in_hospital_death" in summary and "hospital_length_of_stay_days" in summary


@pytest.mark.parametrize("sql", [STUCK_LAST, STUCK_FIRST], ids=["stuck-column-last", "stuck-column-first"])
def test_the_error_names_the_daily_column_that_is_left_and_how_to_compute_it(sql):
    error = validate_sql(sql)["error"]
    assert "lowest_spo2_pct" in error
    assert "AVG/MIN/MAX(CASE WHEN" in error and "per-patient step" in error


def test_a_query_with_only_restorable_columns_is_still_repaired_completely(con):
    sql = SUMMARY_STEP + """SELECT CASE WHEN ventilated_days <= 2 THEN '1-2' ELSE '3+' END AS band,
      COUNT(DISTINCT patient_id) AS n, 100.0 * AVG(in_hospital_death) AS mortality
    FROM patient_ventilation_summary GROUP BY 1"""
    fixed = validate_sql(sql)
    assert fixed["valid"] and fixed["repaired"]
    assert con.execute(fixed["sql"]).df()["n"].sum() == pd.read_csv(DATA)["patient_id"].nunique()


# --- 3. DISTINCT step that dropped a MIN column ------------------------------------------------------------------

RUNS = """WITH day_flags AS (
  SELECT patient_id, primary_diagnosis_category, icu_day,
    CASE WHEN lowest_map_mmhg < 65 AND vasopressor_use = 1 THEN 1 ELSE 0 END AS unstable
  FROM patients
),
instability_runs AS (
  SELECT patient_id, MIN(icu_day) AS first_day_instability, COUNT(*) AS run_len
  FROM (SELECT patient_id, icu_day, icu_day - ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day) AS g
        FROM day_flags WHERE unstable = 1)
  GROUP BY patient_id, g HAVING COUNT(*) >= 2
),
qualifying_patients AS (SELECT DISTINCT t1.patient_id FROM instability_runs t1)
"""
RUNS_QUERY = RUNS + """SELECT t1.primary_diagnosis_category, COUNT(*) AS n, AVG(t1.first_day_instability) AS avg_first
FROM qualifying_patients t1 GROUP BY t1.primary_diagnosis_category"""

# What the author meant, written by hand.
RUNS_BY_HAND = """WITH day_flags AS (
  SELECT patient_id, primary_diagnosis_category, icu_day,
    CASE WHEN lowest_map_mmhg < 65 AND vasopressor_use = 1 THEN 1 ELSE 0 END AS unstable
  FROM patients
),
runs AS (
  SELECT patient_id, MIN(icu_day) AS first_day
  FROM (SELECT patient_id, icu_day, icu_day - ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day) AS g
        FROM day_flags WHERE unstable = 1)
  GROUP BY patient_id, g HAVING COUNT(*) >= 2
),
per_patient AS (SELECT patient_id, MIN(first_day) AS first_day FROM runs GROUP BY patient_id),
category AS (SELECT patient_id, MAX(primary_diagnosis_category) AS primary_diagnosis_category FROM patients GROUP BY patient_id)
SELECT c.primary_diagnosis_category, COUNT(*) AS n, AVG(p.first_day) AS avg_first
FROM per_patient p JOIN category c ON c.patient_id = p.patient_id GROUP BY 1"""


def test_a_distinct_step_that_dropped_a_min_column_gets_it_back_per_patient(con):
    fixed = validate_sql(RUNS_QUERY)
    assert fixed["valid"] and fixed["repaired"], fixed.get("error")
    assert "MIN(t1.first_day_instability) AS first_day_instability" in fixed["sql"]
    mine = con.execute(fixed["sql"]).df().sort_values("primary_diagnosis_category").reset_index(drop=True)
    wanted = con.execute(RUNS_BY_HAND).df().sort_values("primary_diagnosis_category").reset_index(drop=True)
    assert mine["primary_diagnosis_category"].tolist() == wanted["primary_diagnosis_category"].tolist()
    assert mine["n"].tolist() == wanted["n"].tolist()
    assert mine["avg_first"].tolist() == pytest.approx(wanted["avg_first"].tolist())


def test_a_distinct_step_is_not_changed_when_the_column_is_not_a_min_or_max():
    sql = """WITH runs AS (
      SELECT patient_id, COUNT(*) AS run_len FROM patients WHERE mechanical_ventilation = 1 GROUP BY patient_id
    ),
    qualifying AS (SELECT DISTINCT r.patient_id FROM runs r)
    SELECT COUNT(*) AS n, AVG(q.run_len) AS avg_len FROM qualifying q"""
    result = validate_sql(sql)
    assert not result["valid"]
    assert "DISTINCT step cannot carry `run_len`" in result["error"]
    assert "MIN(run_len) AS run_len" in result["error"]


# --- 4. patient-level column through a lookup --------------------------------------------------------------------

# A ROLLUP step cannot take a column, so no step can carry the category; the lookup supplies it.
ROLLUP_STEP = """WITH counted AS (
  SELECT patient_id, COUNT(*) AS n FROM patients WHERE icu_day <= 3 GROUP BY ROLLUP (patient_id)
),
qualifying AS (SELECT patient_id FROM counted WHERE patient_id IS NOT NULL AND n >= 2)
"""


def test_a_patient_level_column_is_read_through_a_lookup_when_no_step_can_carry_it(con):
    sql = ROLLUP_STEP + "SELECT q.primary_diagnosis_category, COUNT(*) AS n FROM qualifying q GROUP BY q.primary_diagnosis_category"
    fixed = validate_sql(sql)
    assert fixed["valid"] and fixed["repaired"], fixed.get("error")
    assert "LEFT JOIN" in fixed["sql"] and "MAX(primary_diagnosis_category)" in fixed["sql"]
    by_hand = """WITH q AS (SELECT patient_id FROM patients WHERE icu_day <= 3 GROUP BY patient_id HAVING COUNT(*) >= 2),
    cat AS (SELECT patient_id, MAX(primary_diagnosis_category) AS primary_diagnosis_category FROM patients GROUP BY patient_id)
    SELECT cat.primary_diagnosis_category, COUNT(*) AS n FROM q JOIN cat ON cat.patient_id = q.patient_id
    GROUP BY cat.primary_diagnosis_category"""
    mine = con.execute(fixed["sql"]).df().sort_values("primary_diagnosis_category").reset_index(drop=True)
    wanted = con.execute(by_hand).df().sort_values("primary_diagnosis_category").reset_index(drop=True)
    assert mine["n"].tolist() == wanted["n"].tolist()
    assert mine.iloc[:, 0].tolist() == wanted.iloc[:, 0].tolist()


def test_a_daily_column_is_never_read_through_a_lookup():
    sql = ROLLUP_STEP + "SELECT AVG(q.lowest_map_mmhg) AS m FROM qualifying q"
    result = validate_sql(sql)
    assert not result["valid"] and "lowest_map_mmhg" in result["error"]


def test_a_column_that_does_not_exist_is_not_invented_by_the_lookup():
    sql = ROLLUP_STEP + "SELECT AVG(q.imaginary_score) AS m FROM qualifying q"
    result = validate_sql(sql)
    assert not result["valid"] and "imaginary_score" in result["error"]


# --- 5. the request tag in the log -------------------------------------------------------------------------------


def _logger_to(stream: io.StringIO, name: str) -> logging.Logger:
    handler = logging.StreamHandler(stream)
    handler.setFormatter(config.TaggedFormatter(config.LOG_FORMAT))
    log = logging.getLogger(name)
    log.handlers = [handler]
    log.propagate = False
    log.setLevel(logging.INFO)
    return log


def test_a_line_carries_the_tag_right_after_the_level_and_is_unchanged_without_one():
    stream = io.StringIO()
    log = _logger_to(stream, "round3.one")
    log.info("WORKFLOW START")
    with config.use_request_tag("a1b2c3"):
        log.info("TOKENS | in=10")
    plain, tagged = stream.getvalue().strip().splitlines()
    assert plain.endswith("| INFO | WORKFLOW START")
    assert tagged.endswith("| INFO [a1b2c3] | TOKENS | in=10")
    assert config.request_tag.get() == ""  # the tag does not outlive the question


def test_two_questions_running_at_once_do_not_mix_their_tags():
    stream = io.StringIO()
    log = _logger_to(stream, "round3.two")
    barrier = threading.Barrier(2)

    def question(tag: str):
        with config.use_request_tag(tag):
            barrier.wait()
            for n in range(20):
                log.info("%s line %s", tag, n)

    threads = [threading.Thread(target=question, args=(tag,)) for tag in ("aaaaaa", "bbbbbb")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    lines = stream.getvalue().strip().splitlines()
    assert len(lines) == 40
    for line in lines:
        mine = "aaaaaa" if "aaaaaa line" in line else "bbbbbb"
        assert f"INFO [{mine}] |" in line


def test_a_thread_that_runs_in_a_copy_of_the_context_keeps_the_tag():
    import contextvars

    stream = io.StringIO()
    log = _logger_to(stream, "round3.three")
    with config.use_request_tag("c0ffee"):
        context = contextvars.copy_context()
    # a copy made inside the question still holds its tag when it runs later, in another thread
    worker = threading.Thread(target=lambda: context.run(log.info, "from the worker"))
    worker.start()
    worker.join()
    assert "INFO [c0ffee] | from the worker" in stream.getvalue()


def test_a_part_of_a_split_question_gets_the_parents_tag_plus_a_suffix():
    parent = config.new_request_tag()
    part = config.new_request_tag(parent)
    assert len(parent) == 6 and part.startswith(parent + ".") and len(part) == 9


def test_the_run_wrapper_tags_each_question_and_keeps_the_tag_for_a_relaxed_retry(monkeypatch):
    import api.main as main

    seen = []

    def inner(request, mounted, on_status=None, relaxing=False, splitting=False):
        seen.append(config.request_tag.get())
        return "done"

    monkeypatch.setattr(main, "_run_sql_agent_inner", inner)
    main._run_sql_agent("r", "m", None, False, False)
    main._run_sql_agent("r", "m", None, False, False)
    assert seen[0] and seen[1] and seen[0] != seen[1]
    assert config.request_tag.get() == ""

    with config.use_request_tag("abc123"):
        main._run_sql_agent("r", "m", None, True, True)   # relaxed retry: same question, same tag
        main._run_sql_agent("r", "m", None, False, True)  # a part: the parent's tag plus a suffix
    assert seen[2] == "abc123"
    assert seen[3].startswith("abc123.") and seen[3] != "abc123"
