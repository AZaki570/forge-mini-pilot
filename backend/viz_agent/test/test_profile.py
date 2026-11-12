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
    assert month["looks_like_date"] and month["time_like_name"] and month["row_order"] == "ascending"
    assert adm["min"] == 3 and adm["max"] == 9 and adm["integer_valued"] is True
    assert "2024-02-01" not in str(profile)


def test_profile_reports_cardinality_and_label_length():
    data = _data(
        [("dx", "string"), ("n", "number")],
        [{"dx": "A very long diagnosis name", "n": 1}, {"dx": "B", "n": 2}, {"dx": "B", "n": 3}],
    )
    dx = build_profile(data)["columns"][0]
    assert dx["distinct"] == 2 and dx["max_label_length"] == 26
