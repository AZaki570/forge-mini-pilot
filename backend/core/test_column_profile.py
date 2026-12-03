"""The column profile says which codes exist, never what they mean, and never exposes identifiers or per-value counts."""
import pandas as pd

from core import column_profile


def frame():
    return pd.DataFrame({"gender": [0, 1, 1, 0, 1], "age": [40, 50, 60, 70, 80], "note": list("abcde")})


def test_a_flag_gets_its_distinct_count_range_and_codes_but_no_counts():
    facts = column_profile.profile_columns(frame(), ["gender"])["gender"]
    assert facts["distinct"] == 2 and facts["codes"] == [0, 1] and facts["min"] == 0 and facts["max"] == 1
    assert "counts" not in facts


def test_a_wide_numeric_column_gets_a_range_but_no_code_list():
    facts = column_profile.profile_columns(frame(), ["age"])["age"]
    assert facts["min"] == 40 and facts["max"] == 80 and facts["mean"] == 60 and facts["distinct"] == 5 and "codes" in facts
    many = pd.DataFrame({"x": range(50)})
    assert "codes" not in column_profile.profile_columns(many, ["x"])["x"]


def test_unknown_columns_are_skipped_and_the_setting_turns_it_off(monkeypatch):
    assert column_profile.profile_columns(frame(), ["nope"]) == {}
    monkeypatch.setenv("SECUREQUERY_COLUMN_PROFILE", "off")
    assert column_profile.profile_columns(frame(), ["gender"]) == {}
