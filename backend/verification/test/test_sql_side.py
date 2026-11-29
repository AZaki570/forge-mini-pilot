"""Converting the SQL agent's FinalResult into a forge Attempt: scalar/table shapes, units, normalised values, and the failed-run cases (no counted_by, truncated, unsupported types); an empty table is a real answer."""

from datetime import date, timedelta
from decimal import Decimal

from forge.contracts import Table
from sql_agent.state import ColumnDefinition, FinalResult, QueryData, QueryMetadata
from verification.sql_side import final_to_attempt, shape_of, sql_columns

KNOWN = ["patient_id", "icu_visit_id", "mechanical_ventilation", "sex", "highest_lactate_mmol_l", "calendar_date"]


def make_final(columns, rows, *, sql="SELECT 1", counted_by="patients", key_columns=(), n_column=None,
               denominator=None, truncated=False, status="success"):
    return FinalResult(
        status=status,
        question="q",
        data=QueryData(
            columns=[ColumnDefinition(key=name, label=name, data_type="string") for name in columns],
            rows=rows,
            row_count=len(rows),
            truncated=truncated,
        ),
        metadata=QueryMetadata(sql=sql, verified=True, counted_by=counted_by, denominator=denominator,
                               key_columns=list(key_columns), n_column=n_column),
    )


VENT_SQL = "SELECT COUNT(DISTINCT patient_id) AS n FROM patients WHERE mechanical_ventilation = 1"
LACTATE_SQL = ("SELECT sex, COUNT(DISTINCT patient_id) AS n, AVG(highest_lactate_mmol_l) AS avg_lactate "
               "FROM patients WHERE highest_lactate_mmol_l IS NOT NULL GROUP BY sex ORDER BY n")


def test_single_value_becomes_scalar_attempt():
    attempt = final_to_attempt(make_final(["n"], [{"n": 40}], sql=VENT_SQL), KNOWN)
    assert attempt.agent == "writer"
    assert attempt.run.ok is True
    assert attempt.run.answer == 40
    assert attempt.reply.unit == "patients"
    assert attempt.columns_in_code == ["mechanical_ventilation", "patient_id"]


def test_grouped_result_becomes_table_attempt():
    rows = [{"sex": "Female", "n": 20, "avg_lactate": 2.1}, {"sex": "Male", "n": 25, "avg_lactate": 2.4}]
    final = make_final(["sex", "n", "avg_lactate"], rows, sql=LACTATE_SQL, counted_by="value",
                       key_columns=["sex"], n_column="n")
    attempt = final_to_attempt(final, KNOWN)
    assert isinstance(attempt.run.answer, Table)
    assert attempt.run.answer.columns == ["sex", "n", "avg_lactate"]
    assert attempt.run.answer.rows == rows
    assert attempt.reply.key_columns == ["sex"]
    assert attempt.reply.n_column == "n"
    assert attempt.reply.unit == "value"


def test_shape_of():
    assert shape_of(make_final(["n"], [{"n": 40}])) == "scalar"
    one_group = make_final(["sex", "n"], [{"sex": "Female", "n": 50}], key_columns=["sex"])
    assert shape_of(one_group) == "table"  # the label must be checked too
    two_groups = make_final(["sex", "n"], [{"sex": "Female", "n": 50}, {"sex": "Male", "n": 50}], key_columns=["sex"])
    assert shape_of(two_groups) == "table"


def test_patient_days_maps_to_days():
    final = make_final(["pct"], [{"pct": 12.5}], counted_by="percent", denominator="patient_days")
    attempt = final_to_attempt(final, KNOWN)
    assert attempt.reply.unit == "percent"
    assert attempt.reply.denominator == "days"
    assert final_to_attempt(make_final(["n"], [{"n": 58}], counted_by="patient_days"), KNOWN).reply.unit == "days"


def test_decimals_and_dates_are_normalised():
    rows = [{"calendar_date": date(2025, 7, 2), "n": Decimal("3")}, {"calendar_date": date(2025, 7, 3), "n": Decimal("4")}]
    final = make_final(["calendar_date", "n"], rows, counted_by="patient_days", key_columns=["calendar_date"])
    table = final_to_attempt(final, KNOWN).run.answer
    assert table.rows[0] == {"calendar_date": "2025-07-02T00:00:00", "n": 3.0}


def test_missing_counted_by_is_failed_run():
    attempt = final_to_attempt(make_final(["n"], [{"n": 40}], counted_by=None), KNOWN)
    assert attempt.run.ok is False
    assert attempt.run.error == "SQL agent did not say what it counted"


def test_truncated_is_failed_run():
    attempt = final_to_attempt(make_final(["n"], [{"n": 1}], truncated=True), KNOWN)
    assert attempt.run.ok is False
    assert attempt.run.error == "answer table has more than 100 rows, too large to check"


def test_zero_rows_is_a_real_answer_not_a_failure():
    """"No group qualifies" is an answer. Two empty answers agree; the referee compares them like any other table."""
    attempt = final_to_attempt(make_final(["n"], []), KNOWN)
    assert attempt.run.ok is True
    assert attempt.run.answer.rows == [] and attempt.run.answer.columns == ["n"]


def test_non_success_result_is_failed_run():
    final = FinalResult(status="error", question="q", error="boom")
    attempt = final_to_attempt(final, KNOWN)
    assert attempt.run.ok is False
    assert attempt.run.error == "SQL agent did not return an answer"


def test_sql_columns_ignores_aliases_and_tables():
    assert sql_columns(LACTATE_SQL, KNOWN) == ["highest_lactate_mmol_l", "patient_id", "sex"]
    assert sql_columns("not sql at all (((", KNOWN) == []


def test_date_strings_from_duckdb_are_kept_as_dates():
    rows = [{"calendar_date": "2025-07-02", "n": 3}, {"calendar_date": "2025-07-03", "n": 4}]
    final = make_final(["calendar_date", "n"], rows, counted_by="patient_days", key_columns=["calendar_date"])
    assert final_to_attempt(final, KNOWN).run.answer.rows[0]["calendar_date"] in ("2025-07-02", "2025-07-02T00:00:00")


def test_uncheckable_value_type_is_failed_run_not_crash():
    final = make_final(["stay_length"], [{"stay_length": timedelta(days=3)}], counted_by="value")
    attempt = final_to_attempt(final, KNOWN)
    assert attempt.run.ok is False
    assert attempt.run.error == "answer has a value type that can't be checked"


def test_one_row_with_a_label_is_a_table_so_the_label_is_checked():
    final = make_final(["sex", "pct"], [{"sex": "Male", "pct": 12.0}], counted_by="percent",
                       denominator="patients", key_columns=["sex"])
    assert shape_of(final) == "table"
    assert isinstance(final_to_attempt(final, KNOWN).run.answer, Table)


def test_count_column_is_not_a_value_column():
    final = make_final(["mean_age", "n"], [{"mean_age": 61.6, "n": 100}], counted_by="value", n_column="n")
    assert shape_of(final) == "scalar"
    assert final_to_attempt(final, KNOWN).run.answer == 61.6


def test_a_fractional_answer_labelled_as_a_count_is_treated_as_a_value():
    """Average age by sex is a measurement; the SQL agent sometimes calls it "patients"."""
    from verification.sql_side import final_to_attempt
    final = make_final(["sex", "average_age"], [{"sex": "Female", "average_age": 66.2}, {"sex": "Male", "average_age": 61.4}],
                       sql="SELECT sex, AVG(age_years) AS average_age FROM patients GROUP BY sex", counted_by="patients",
                       key_columns=["sex"])
    attempt = final_to_attempt(final, ["sex", "age_years", "patient_id"])
    assert attempt.reply.unit == "value"


def test_a_whole_number_count_keeps_its_unit():
    from verification.sql_side import final_to_attempt
    final = make_final(["sex", "n"], [{"sex": "Female", "n": 8}, {"sex": "Male", "n": 6}],
                       sql="SELECT sex, COUNT(DISTINCT patient_id) AS n FROM patients GROUP BY sex", counted_by="patients",
                       key_columns=["sex"])
    assert final_to_attempt(final, ["sex", "patient_id"]).reply.unit == "patients"


def test_missing_key_columns_are_inferred_from_the_text_columns():
    from verification.sql_side import final_to_attempt
    final = make_final(["sex", "average_age"], [{"sex": "Female", "average_age": 66.2}, {"sex": "Male", "average_age": 61.4}],
                       sql="SELECT sex, AVG(age_years) AS average_age FROM patients GROUP BY sex", counted_by="value")
    assert final_to_attempt(final, ["sex", "age_years"]).reply.key_columns == ["sex"]


def test_declared_key_columns_are_never_overridden():
    from verification.sql_side import final_to_attempt
    final = make_final(["grp", "n"], [{"grp": "a", "n": 1}, {"grp": "b", "n": 2}], key_columns=["grp"])
    assert final_to_attempt(final, ["grp"]).reply.key_columns == ["grp"]


def test_an_average_the_agent_did_not_label_is_a_value_but_a_count_is_not_guessed():
    from verification.sql_side import final_to_attempt
    avg = make_final(["a"], [{"a": 3.5}], sql="SELECT AVG(age_years) AS a FROM patients", counted_by=None)
    assert final_to_attempt(avg, ["age_years"]).run.ok and final_to_attempt(avg, ["age_years"]).reply.unit == "value"
    count = make_final(["n"], [{"n": 3}], sql="SELECT COUNT(*) AS n FROM patients", counted_by=None)
    attempt = final_to_attempt(count, ["patient_id"])
    assert not attempt.run.ok and "did not say what it counted" in attempt.run.error


def test_a_loosely_named_count_column_is_matched_to_the_real_one():
    final = make_final(["category", "patient_count"], [{"category": "a", "patient_count": 3}],
                       key_columns=["category"], n_column="count")
    assert final_to_attempt(final, ["patient_id"]).reply.n_column == "patient_count"
    nothing = make_final(["category", "total"], [{"category": "a", "total": 3}],
                         key_columns=["category"], n_column="count")
    assert final_to_attempt(nothing, ["patient_id"]).reply.n_column is None
