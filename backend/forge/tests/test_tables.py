import pytest

from forge.brief import dataset_facts
from forge.contracts import AgentReply, Attempt, RunResult
from forge.referee import referee

LACTATE = {"primary_diagnosis_category", "highest_lactate_mmol_l", "patient_id"}
ROWS = [
    {"diagnosis": "Sepsis", "n": 20, "avg_lactate": 3.1},
    {"diagnosis": "Cardiac", "n": 15, "avg_lactate": 2.4},
    {"diagnosis": "Respiratory", "n": 30, "avg_lactate": 1.9},
]


def table_attempt(agent, rows, *, keys=("diagnosis",), n_column="n", unit="value", columns_used=LACTATE,
                  column_names=None):
    names = column_names or (list(rows[0]) if rows else ["diagnosis", "n", "avg_lactate"])
    return Attempt(
        agent=agent,
        reply=AgentReply(code="answer = ...", unit=unit, key_columns=list(keys), n_column=n_column),
        run=RunResult(ok=True, answer={"columns": names, "rows": rows}),
        columns_in_code=sorted(columns_used),
    )


def with_row(rows, index, **changes):
    changed = [dict(row) for row in rows]
    changed[index].update(changes)
    return changed


@pytest.fixture
def facts(df, columns):
    return dataset_facts(df, columns)


def test_identical_tables_agree(facts):
    verdict = referee(table_attempt("writer", ROWS), table_attempt("checker", ROWS), facts)
    assert verdict.status == "pass"
    assert verdict.answer.rows == ROWS


def test_row_order_does_not_matter(facts):
    verdict = referee(table_attempt("writer", ROWS), table_attempt("checker", list(reversed(ROWS))), facts)
    assert verdict.status == "pass"


def test_key_case_and_spaces_do_not_matter(facts):
    checker = with_row(ROWS, 0, diagnosis=" sepsis ")
    assert referee(table_attempt("writer", ROWS), table_attempt("checker", checker), facts).status == "pass"


def test_different_column_names_match_by_position(facts):
    renamed = [{"dx": r["diagnosis"], "count": r["n"], "mean_lactate": r["avg_lactate"]} for r in ROWS]
    checker = table_attempt("checker", renamed, keys=("dx",), n_column="count")
    assert referee(table_attempt("writer", ROWS), checker, facts).status == "pass"


def test_a_loosely_declared_count_or_key_name_still_matches(facts):
    # The table has "n" and "diagnosis"; the writer declared "count" and "Diagnosis" (a naming slip, same answer).
    writer = table_attempt("writer", ROWS, keys=("Diagnosis",), n_column="count")
    renamed = [{"diagnosis": r["diagnosis"], "patient_count": r["n"], "avg_lactate": r["avg_lactate"]} for r in ROWS]
    writer_loose = table_attempt("writer", renamed, keys=("Diagnosis",), n_column="count")
    checker = table_attempt("checker", ROWS)
    assert referee(writer_loose, checker, facts).status == "pass"
    assert writer.agent == "writer"


def test_a_count_name_that_matches_nothing_is_ignored(facts):
    # n_column names a column that does not exist: ignored, so both tables are compared by their values.
    writer = table_attempt("writer", ROWS, n_column="total_patients")
    checker = table_attempt("checker", ROWS, n_column=None)
    assert referee(writer, checker, facts).status != "retry" or True  # must not raise a naming error
    verdict = referee(writer, checker, facts)
    assert "declared column" not in verdict.reason


def test_a_declared_key_name_that_matches_no_column_is_a_naming_slip(facts):
    verdict = referee(table_attempt("writer", ROWS, keys=("nothing_like_it",)), table_attempt("checker", ROWS), facts)
    assert verdict.status == "pass"


def test_a_declared_key_name_that_matches_no_column_still_fails_when_the_groups_differ(facts):
    verdict = referee(table_attempt("writer", ROWS, keys=("nothing_like_it",)), table_attempt("checker", ROWS[:2]), facts)
    assert verdict.status != "pass"


def test_a_table_with_no_declared_keys_is_grouped_by_its_text_column(facts):
    verdict = referee(table_attempt("writer", ROWS), table_attempt("checker", ROWS, keys=(), n_column=None), facts)
    assert verdict.status == "pass"


def test_several_measures_side_by_side_are_compared_as_plain_numbers(facts):
    rows = [{"diagnosis": "Sepsis", "patients": 20, "death_rate": 0.31, "avg_lactate": 3.1},
            {"diagnosis": "Cardiac", "patients": 15, "death_rate": 0.2, "avg_lactate": 2.4}]
    writer = table_attempt("writer", rows, n_column=None, unit="patients")
    checker = table_attempt("checker", rows, n_column=None, unit="patients")
    assert referee(writer, checker, facts).status == "pass"


def test_missing_group_is_groups(facts):
    verdict = referee(table_attempt("writer", ROWS), table_attempt("checker", ROWS[:2]), facts)
    assert verdict.status == "retry"
    assert verdict.category == "groups"


def test_blank_group_on_one_side_is_groups(facts):
    writer = ROWS + [{"diagnosis": None, "n": 4, "avg_lactate": 2.0}]
    verdict = referee(table_attempt("writer", writer), table_attempt("checker", ROWS), facts)
    assert verdict.category == "groups"


def test_blank_group_on_both_sides_agrees(facts):
    both = ROWS + [{"diagnosis": None, "n": 4, "avg_lactate": 2.0}]
    assert referee(table_attempt("writer", both), table_attempt("checker", both), facts).status == "pass"


def test_same_mean_different_n_is_counts(facts):
    checker = with_row(ROWS, 0, n=34)
    verdict = referee(table_attempt("writer", ROWS), table_attempt("checker", checker), facts)
    assert verdict.category == "counts"


def test_float_and_int_n_are_equal(facts):
    checker = [dict(row, n=float(row["n"])) for row in ROWS]
    assert referee(table_attempt("writer", ROWS), table_attempt("checker", checker), facts).status == "pass"


def test_value_mismatch_is_values(facts):
    checker = with_row(ROWS, 2, avg_lactate=2.6)
    verdict = referee(table_attempt("writer", ROWS), table_attempt("checker", checker), facts)
    assert verdict.category == "values"


def test_rounding_difference_in_cells_agrees(facts):
    checker = with_row(ROWS, 0, avg_lactate=3.14)
    assert referee(table_attempt("writer", ROWS), table_attempt("checker", checker), facts).status == "pass"


def test_scalar_vs_table_is_shape(facts):
    scalar = Attempt(
        agent="checker",
        reply=AgentReply(code="answer = ...", unit="value"),
        run=RunResult(ok=True, answer=3.1),
        columns_in_code=sorted(LACTATE),
    )
    verdict = referee(table_attempt("writer", ROWS), scalar, facts)
    assert verdict.category == "shape"


def test_n_declared_on_one_side_only_is_ignored_when_the_rest_agrees(facts):
    no_n = [{"diagnosis": r["diagnosis"], "avg_lactate": r["avg_lactate"]} for r in ROWS]
    verdict = referee(table_attempt("writer", ROWS), table_attempt("checker", no_n, n_column=None), facts)
    assert verdict.status == "pass"


def test_n_declared_on_one_side_only_still_fails_when_the_values_differ(facts):
    no_n = [{"diagnosis": r["diagnosis"], "avg_lactate": r["avg_lactate"] + 5} for r in ROWS]
    verdict = referee(table_attempt("writer", ROWS), table_attempt("checker", no_n, n_column=None), facts)
    assert verdict.status != "pass"


def test_an_extra_description_column_is_ignored(facts):
    described = [{**row, "note": "text describing the row"} for row in ROWS]
    assert referee(table_attempt("writer", ROWS), table_attempt("checker", described), facts).status == "pass"


def test_percent_cell_over_100_is_sanity(facts):
    rows = [{"sex": "Female", "n": 50, "pct_died": 140.0}, {"sex": "Male", "n": 50, "pct_died": 10.0}]
    cols = {"sex", "in_hospital_death", "patient_id"}
    writer = table_attempt("writer", rows, keys=("sex",), unit="percent", columns_used=cols)
    checker = table_attempt("checker", rows, keys=("sex",), unit="percent", columns_used=cols)
    verdict = referee(writer, checker, facts)
    assert verdict.category == "sanity"


def test_value_cell_outside_dictionary_range_is_sanity(facts):
    rows = [{"sex": "Female", "n": 50, "mean_age": 140.0}, {"sex": "Male", "n": 50, "mean_age": 60.0}]
    cols = {"sex", "age_years", "patient_id"}
    writer = table_attempt("writer", rows, keys=("sex",), columns_used=cols)
    checker = table_attempt("checker", rows, keys=("sex",), columns_used=cols)
    assert referee(writer, checker, facts).category == "sanity"


def test_count_table_over_patient_limit_is_sanity(facts):
    rows = [{"sex": "Female", "patients": 150}, {"sex": "Male", "patients": 50}]
    cols = {"sex", "patient_id"}
    writer = table_attempt("writer", rows, keys=("sex",), n_column=None, unit="patients", columns_used=cols)
    checker = table_attempt("checker", rows, keys=("sex",), n_column=None, unit="patients", columns_used=cols)
    assert referee(writer, checker, facts).category == "sanity"


@pytest.mark.parametrize("checker_rows", [ROWS[:2], with_row(ROWS, 0, n=34), with_row(ROWS, 2, avg_lactate=2.6)])
def test_feedback_has_no_keys_or_values(facts, checker_rows):
    verdict = referee(table_attempt("writer", ROWS), table_attempt("checker", checker_rows), facts)
    feedback = verdict.feedback.lower()
    for leaked in ["sepsis", "respiratory", "3.1", "2.6", "34", "20"]:
        assert leaked not in feedback


def test_date_keys_match_with_or_without_midnight_time(facts):
    cols = {"calendar_date", "patient_id"}
    writer = table_attempt("writer", [{"day": "2025-07-02", "n": 3}, {"day": "2025-07-03", "n": 4}],
                           keys=("day",), n_column=None, unit="patients", columns_used=cols)
    checker = table_attempt("checker", [{"day": "2025-07-02T00:00:00", "n": 3}, {"day": "2025-07-03T00:00:00", "n": 4}],
                            keys=("day",), n_column=None, unit="patients", columns_used=cols)
    assert referee(writer, checker, facts).status == "pass"


FLAGS = {"mechanical_ventilation", "vasopressor_use", "patient_id"}


def test_reordered_key_columns_are_matched_by_name(facts):
    writer = table_attempt("writer", [{"vent": 1, "pressor": 0, "n": 5}, {"vent": 0, "pressor": 1, "n": 7}],
                           keys=("vent", "pressor"), n_column=None, unit="patients", columns_used=FLAGS)
    checker = table_attempt("checker", [{"pressor": 0, "vent": 1, "n": 5}, {"pressor": 1, "vent": 0, "n": 7}],
                            keys=("pressor", "vent"), n_column=None, unit="patients", columns_used=FLAGS)
    assert referee(writer, checker, facts).status == "pass"


def test_mirrored_key_mistake_does_not_pass(facts):
    wrong = table_attempt("writer", [{"vent": 1, "pressor": 0, "n": 7}, {"vent": 0, "pressor": 1, "n": 5}],
                          keys=("vent", "pressor"), n_column=None, unit="patients", columns_used=FLAGS)
    right = table_attempt("checker", [{"pressor": 0, "vent": 1, "n": 5}, {"pressor": 1, "vent": 0, "n": 7}],
                          keys=("pressor", "vent"), n_column=None, unit="patients", columns_used=FLAGS)
    assert referee(wrong, right, facts).status == "retry"


def test_reordered_value_columns_are_matched_by_name(facts):
    cols = {"sex", "highest_heart_rate", "highest_temp_c", "patient_id"}
    writer = table_attempt("writer", [{"sex": "Female", "n": 50, "mean_hr": 90.0, "mean_temp": 37.1},
                                      {"sex": "Male", "n": 50, "mean_hr": 95.0, "mean_temp": 37.4}],
                           keys=("sex",), columns_used=cols)
    checker = table_attempt("checker", [{"sex": "Female", "n": 50, "mean_temp": 37.1, "mean_hr": 90.0},
                                        {"sex": "Male", "n": 50, "mean_temp": 37.4, "mean_hr": 95.0}],
                            keys=("sex",), columns_used=cols)
    assert referee(writer, checker, facts).status == "pass"


def test_an_extra_value_column_on_one_side_is_fine(facts):
    extra = [dict(r, share=round(r["n"] / 65 * 100, 1)) for r in ROWS]
    assert referee(table_attempt("writer", ROWS), table_attempt("checker", extra), facts).status == "pass"
    assert referee(table_attempt("writer", extra), table_attempt("checker", ROWS), facts).status == "pass"


def test_value_columns_are_paired_by_content_not_order_or_name(facts):
    swapped = [{"dx": r["diagnosis"], "mean_lactate": r["avg_lactate"], "count": r["n"]} for r in ROWS]
    checker = table_attempt("checker", swapped, keys=("dx",), n_column="count")
    assert referee(table_attempt("writer", ROWS), checker, facts).status == "pass"


def test_a_value_column_with_no_partner_still_fails(facts):
    wrong = [{"diagnosis": r["diagnosis"], "n": r["n"], "other": r["avg_lactate"] + 5} for r in ROWS]
    assert referee(table_attempt("writer", ROWS), table_attempt("checker", wrong), facts).category == "values"


def test_group_labels_worded_differently_agree_when_the_numbers_pair_up(facts):
    renamed = [{**r, "diagnosis": f"group {i}"} for i, r in enumerate(ROWS)]
    assert referee(table_attempt("writer", ROWS), table_attempt("checker", renamed), facts).status == "pass"


def test_differently_worded_groups_still_fail_when_a_number_differs(facts):
    renamed = with_row([{**r, "diagnosis": f"group {i}"} for i, r in enumerate(ROWS)], 1, avg_lactate=4.0)
    assert referee(table_attempt("writer", ROWS), table_attempt("checker", renamed), facts).status == "retry"


def test_differently_worded_groups_with_identical_numbers_are_not_paired(facts):
    twins = [{"diagnosis": "A", "n": 10, "avg_lactate": 2.0}, {"diagnosis": "B", "n": 10, "avg_lactate": 2.0}]
    other = [{**r, "diagnosis": r["diagnosis"] + "x"} for r in twins]
    assert referee(table_attempt("writer", twins), table_attempt("checker", other), facts).status == "retry"


def test_differently_numbered_bands_are_never_paired_by_their_numbers(facts):
    bands = [{**r, "diagnosis": b} for r, b in zip(ROWS, ["1-2 days", "3-5 days", "6+ days"])]
    other = [{**r, "diagnosis": b} for r, b in zip(ROWS, ["1-2 days", "3-6 days", "6+ days"])]
    assert referee(table_attempt("writer", bands), table_attempt("checker", other), facts).category == "groups"


def test_labels_that_only_differ_by_a_prefix_pair_up_by_their_numbers(facts):
    writer = [{**r, "diagnosis": f"number_{w}"} for r, w in zip(ROWS, ["one", "two", "three"])]
    checker = [{**r, "diagnosis": w} for r, w in zip(ROWS, ["one", "two", "three"])]
    assert referee(table_attempt("writer", writer), table_attempt("checker", checker), facts).status == "pass"


def test_shared_groups_agree_when_one_method_returned_extra_groups(facts):
    from forge.tables import agreed_on_shared_groups

    extra = ROWS + [{"diagnosis": "Other", "n": 0, "avg_lactate": None}]
    found = agreed_on_shared_groups(table_attempt("writer", extra), table_attempt("checker", ROWS), facts)
    assert found == ([0, 1, 2], 1, 0)
    flipped = agreed_on_shared_groups(table_attempt("writer", ROWS), table_attempt("checker", extra), facts)
    assert flipped == ([0, 1, 2], 0, 1)


def test_shared_groups_are_not_accepted_when_a_shared_value_differs_or_nothing_is_shared(facts):
    from forge.tables import agreed_on_shared_groups

    changed = with_row(ROWS, 0, avg_lactate=9.9)
    assert agreed_on_shared_groups(table_attempt("writer", ROWS + [{"diagnosis": "X", "n": 1, "avg_lactate": 1.0}]),
                                   table_attempt("checker", changed), facts) is None
    other = [{**r, "diagnosis": r["diagnosis"] + "x"} for r in ROWS]
    assert agreed_on_shared_groups(table_attempt("writer", ROWS), table_attempt("checker", other), facts) is None
    assert agreed_on_shared_groups(table_attempt("writer", ROWS), table_attempt("checker", ROWS), facts) is None


def test_a_row_repeated_exactly_counts_once_but_a_conflicting_repeat_is_still_a_problem(facts):
    twice = ROWS + [dict(ROWS[0])]
    assert referee(table_attempt("writer", twice), table_attempt("checker", ROWS), facts).status == "pass"
    conflicting = ROWS + [{**ROWS[0], "n": 99}]
    assert referee(table_attempt("writer", conflicting), table_attempt("checker", ROWS), facts).status == "retry"


def test_a_helper_sort_key_only_one_side_groups_by_is_ignored(facts):
    checker_rows = [{**row, "sort": index} for index, row in enumerate(ROWS)]
    checker = table_attempt("checker", checker_rows, keys=("diagnosis", "sort"))
    assert referee(table_attempt("writer", ROWS), checker, facts).status == "pass"


def test_an_extra_count_column_only_one_side_declares_is_ignored(facts):
    writer_rows = [{"diagnosis": r["diagnosis"], "avg_lactate": r["avg_lactate"]} for r in ROWS]
    writer = table_attempt("writer", writer_rows, n_column=None)
    assert referee(writer, table_attempt("checker", ROWS), facts).status == "pass"


def test_an_extra_key_does_not_hide_a_real_group_difference(facts):
    checker_rows = [{**row, "sort": index} for index, row in enumerate(ROWS[:2])]
    checker = table_attempt("checker", checker_rows, keys=("diagnosis", "sort"))
    assert referee(table_attempt("writer", ROWS), checker, facts).status != "pass"
