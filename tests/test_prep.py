import pandas as pd

from forge.prep import apply_fixes, find_issues


def test_parse_dictionary_ranges(columns):
    assert columns["age_years"].valid_range == (18.0, 95.0)
    assert columns["lowest_gcs"].valid_range == (3.0, 15.0)
    assert columns["patient_id"].valid_range is None
    assert columns["sex"].allowed_values == ["Female", "Male"]


def test_clean_data_has_no_issues(df, columns):
    assert find_issues(df, columns) == []


def test_sentinel_age_is_flagged_and_fixed(df, columns):
    dirty = df.copy()
    dirty.loc[0, "age_years"] = 999
    issues = find_issues(dirty, columns)
    assert [i.id for i in issues] == ["age_years:sentinel"]

    cleaned, log = apply_fixes(dirty, issues, {"age_years:sentinel"})

    assert pd.isna(cleaned.loc[0, "age_years"])
    assert dirty.loc[0, "age_years"] == 999
    assert log == ["age_years:sentinel: changed 1 rows"]


def test_out_of_range_age(df, columns):
    dirty = df.copy()
    dirty.loc[0, "age_years"] = 130
    assert [i.id for i in find_issues(dirty, columns)] == ["age_years:range"]


def test_case_variant_is_renamed(df, columns):
    dirty = df.copy()
    dirty.loc[0, "sex"] = "female"
    issues = find_issues(dirty, columns)
    assert [i.id for i in issues] == ["sex:rename:female"]

    cleaned, _ = apply_fixes(dirty, issues, {"sex:rename:female"})

    assert cleaned.loc[0, "sex"] == "Female"


def test_unknown_category_set_missing(df, columns):
    dirty = df.copy()
    dirty.loc[0, "sex"] = "X"
    issues = find_issues(dirty, columns)
    assert [i.id for i in issues] == ["sex:unknown:X"]

    cleaned, _ = apply_fixes(dirty, issues, {"sex:unknown:X"})

    assert pd.isna(cleaned.loc[0, "sex"])


def test_unaccepted_fix_changes_nothing(df, columns):
    dirty = df.copy()
    dirty.loc[0, "age_years"] = 999
    dirty.loc[1, "sex"] = "female"
    issues = find_issues(dirty, columns)

    cleaned, log = apply_fixes(dirty, issues, set())

    pd.testing.assert_frame_equal(cleaned, dirty)
    assert log == []


def test_age_below_range_is_flagged(df, columns):
    dirty = df.copy()
    dirty.loc[0, "age_years"] = 10
    assert [i.id for i in find_issues(dirty, columns)] == ["age_years:range"]


def test_upper_case_variant_is_renamed(df, columns):
    dirty = df.copy()
    dirty.loc[0, "sex"] = "MALE"
    issues = find_issues(dirty, columns)
    assert [i.id for i in issues] == ["sex:rename:MALE"]

    cleaned, _ = apply_fixes(dirty, issues, {"sex:rename:MALE"})

    assert cleaned.loc[0, "sex"] == "Male"


def test_outlier_is_flagged_not_fixed(df, columns):
    dirty = df.copy()
    dirty.loc[0, "highest_lactate_mmol_l"] = 250
    issues = find_issues(dirty, columns)
    outlier = [i for i in issues if i.id == "highest_lactate_mmol_l:outlier"]
    assert len(outlier) == 1
    assert "250" in outlier[0].question and "Please check them" in outlier[0].question

    unchanged, log = apply_fixes(dirty, issues, set())
    assert unchanged.loc[0, "highest_lactate_mmol_l"] == 250
    assert log == []


def test_accepted_outlier_becomes_missing(df, columns):
    dirty = df.copy()
    dirty.loc[0, "highest_lactate_mmol_l"] = 250
    issues = find_issues(dirty, columns)
    cleaned, log = apply_fixes(dirty, issues, {"highest_lactate_mmol_l:outlier"})
    assert pd.isna(cleaned.loc[0, "highest_lactate_mmol_l"])
    assert log == ["highest_lactate_mmol_l:outlier: changed 1 rows"]


def test_low_extreme_is_not_an_outlier(df, columns):
    dirty = df.copy()
    dirty.loc[0, "lowest_pao2_fio2_ratio"] = 30  # severe lung failure, real
    assert not any(i.id.endswith(":outlier") for i in find_issues(dirty, columns))


def test_ranged_column_uses_range_not_outliers(df, columns):
    dirty = df.copy()
    dirty.loc[0, "age_years"] = 94
    assert find_issues(dirty, columns) == []


def test_small_column_has_no_outlier_flag(df, columns):
    small = df.head(15).copy()
    small.loc[0, "highest_lactate_mmol_l"] = 250
    assert not any(i.id.endswith(":outlier") for i in find_issues(small, columns))


def test_numbers_stored_as_text_are_checked(df, columns):
    dirty = df.copy()
    dirty["age_years"] = dirty["age_years"].astype(str)
    dirty.loc[0, "age_years"] = "999"
    assert [i.id for i in find_issues(dirty, columns)] == ["age_years:sentinel"]


def test_backend_uses_forge_prep():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    import api.main
    import forge.prep
    assert api.main.find_issues is forge.prep.find_issues
