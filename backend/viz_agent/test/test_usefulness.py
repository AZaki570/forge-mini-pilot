"""A chart that only repeats the table (one bar, 0 0 0, 100 0 0) is not made, and the chart model is not asked."""
import pytest
from viz_agent.test.helpers import FakeVizAgent, charted, sql_result
from viz_agent import visualize_result
from viz_agent.usefulness import chart_carries_information, has_chartable_numbers, repeated_share
from sql_agent.state import Presentation


@pytest.fixture(autouse=True)
def _filter_on(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_VIZ_FILTER", "on")


def data(values, key="rate"):
    return sql_result(["group", key], [{"group": f"g{i}", key: v} for i, v in enumerate(values)]).data


def bar(y="rate"):
    return Presentation(type="bar", x_axis="group", y_axis=y)


def test_repeated_share():
    assert repeated_share([]) == 1.0 and repeated_share([5, 5, 5]) == 1.0 and repeated_share([1, 2, 3]) == 1 / 3


def test_single_bars_flat_values_and_mostly_repeated_values_are_not_charts():
    for values in ([40], [40, 55], [0, 0, 0], [100, 0, 0], [5, 5, 9], [0, 0, 0, 0, 0, 12]):
        assert not chart_carries_information(data(values), bar()), values
        assert not has_chartable_numbers(data(values)) or len(values) > 3


def test_a_real_comparison_is_a_chart():
    for values in ([100, 20, 0], [10, 20, 30], [1, 2, 3, 3], [0, 0, 4, 7, 9, 12]):
        assert chart_carries_information(data(values), bar()), values
        assert has_chartable_numbers(data(values))


def test_pie_scatter_forest_and_survival_rules():
    assert not chart_carries_information(data([10, 5]), Presentation(type="pie", x_axis="group", y_axis="rate"))
    assert not chart_carries_information(data([1, 1, 1]), Presentation(type="pie", x_axis="group", y_axis="rate"))
    assert chart_carries_information(data([10, 5, 3]), Presentation(type="pie", x_axis="group", y_axis="rate"))
    rows = [{"x": 1, "y": 2}, {"x": 2, "y": 3}, {"x": 3, "y": 5}]
    scatter = sql_result(["x", "y"], rows).data
    assert chart_carries_information(scatter, Presentation(type="scatter", x_axis="x", y_axis="y"))
    assert not chart_carries_information(sql_result(["x", "y"], rows[:2]).data, Presentation(type="scatter", x_axis="x", y_axis="y"))
    assert chart_carries_information(data([1.2], key="est"), Presentation(type="forest", x_axis="est", y_axis="group"))


def test_the_chart_model_is_not_asked_when_the_data_cannot_support_a_chart():
    quiet = FakeVizAgent([{"type": "bar", "x_axis": "group", "y_axis": "rate"}])
    final = visualize_result(quiet, sql_result(["group", "rate"], [{"group": f"g{i}", "rate": 0} for i in range(3)]))
    assert quiet.messages == []  # nothing to chart, so no model call was spent
    assert final.presentations == [] and final.presentation.type == "table"
    assert final.data.row_count == 3  # the table is untouched


def test_a_useless_proposal_is_dropped_but_a_useful_one_is_kept():
    columns, rows = ["group", "rate", "count"], [{"group": f"g{i}", "rate": r, "count": 1} for i, r in enumerate([40, 10, 25, 5])]
    final = charted(columns, rows, [
        {"type": "bar", "x_axis": "group", "y_axis": "count", "title": "all ones"},
        {"type": "bar", "x_axis": "group", "y_axis": "rate", "title": "real"},
    ])
    assert [p.title for p in final.presentations] == ["real"]
    only_dead = charted(columns, rows, [{"type": "bar", "x_axis": "group", "y_axis": "count"}])
    assert only_dead.presentations == [] and only_dead.presentation.type == "table"
