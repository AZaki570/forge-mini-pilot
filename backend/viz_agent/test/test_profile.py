"""The value-free column profile the chart model sees: types, cardinality, label length, and that a column's name never decides it is a time axis (the dictionary does)."""

from sql_agent.state import ColumnDefinition, QueryData
from viz_agent.profile import build_profile


def _data(columns, rows):
    return QueryData(
        columns=[ColumnDefinition(key=k, label=k, data_type=t) for k, t in columns],
        rows=rows,
        row_count=len(rows),
    )


def test_profile_describes_columns_without_values():
    data = _data(
        [("month", "string"), ("admissions", "number")],
        [{"month": "2024-01-01", "admissions": 3}, {"month": "2024-02-01", "admissions": 5},
         {"month": "2024-03-01", "admissions": 9}],
    )
    profile = build_profile(data)
    month, adm = profile["columns"]
    assert month["looks_like_date"] and month["time_like"] and month["row_order"] == "ascending"
    assert adm["min"] == 3 and adm["max"] == 9 and adm["integer_valued"] is True
    assert "2024-02-01" not in str(profile)


def test_profile_reports_cardinality_and_label_length():
    data = _data(
        [("dx", "string"), ("n", "number")],
        [{"dx": "A very long diagnosis name", "n": 1}, {"dx": "B", "n": 2}, {"dx": "B", "n": 3}],
    )
    dx = build_profile(data)["columns"][0]
    assert dx["distinct"] == 2 and dx["max_label_length"] == 26


def test_a_columns_name_never_decides_that_it_is_a_time_axis():
    from viz_agent.profile import is_simple_shape

    rows = [{"week": i, "n": i * 2} for i in range(1, 6)]
    data = _data([("week", "number"), ("n", "number")], rows)
    profile = build_profile(data)
    assert "time_like" not in profile["columns"][0]  # named like a period, but nothing says it is one
    assert not is_simple_shape(data)
    # the dictionary says it is the day index: then it is a time axis
    assert build_profile(data, frozenset({"week"}))["columns"][0]["time_like"] is True
    assert is_simple_shape(data, frozenset({"week"}))


def test_dictionary_time_columns_follow_declared_type_and_the_day_role():
    import pandas as pd
    from viz_agent.profile import dictionary_time_columns

    frame = pd.DataFrame({"subject": [1, 1, 2], "hospital_day": [1, 2, 1], "admit": ["2024-01-01"] * 3, "x": [1.0, 2.0, 3.0]})
    dictionary = pd.DataFrame([
        {"variable": "subject", "level": "Patient", "type": "integer", "units_or_values": "", "description": "Unique patient identifier"},
        {"variable": "hospital_day", "level": "Day", "type": "integer", "units_or_values": "", "description": "Day number of the stay"},
        {"variable": "admit", "level": "Visit", "type": "date", "units_or_values": "", "description": "Admission date"},
        {"variable": "x", "level": "Day", "type": "numeric", "units_or_values": "", "description": "A lab value"},
    ])
    assert dictionary_time_columns(frame, dictionary) == frozenset({"hospital_day", "admit"})
