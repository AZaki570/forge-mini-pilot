"""Chart validation in visualize_result: downgrades (grouped pie, 1-D heatmap), fallbacks to a table, Kaplan-Meier and forest rules, hallucinated columns dropped, model failure falling back to inferred charts."""

from sql_agent.state import FinalResult
from viz_agent.test.helpers import FakeVizAgent, charted, sql_result
from viz_agent import visualize_result

SEX_UNIT = (
    ["sex", "count", "unit"],
    [
        {"sex": "Female", "count": 8, "unit": "A"},
        {"sex": "Female", "count": 5, "unit": "B"},
        {"sex": "Male", "count": 6, "unit": "A"},
        {"sex": "Male", "count": 4, "unit": "B"},
    ],
)


def test_sql_agent_output_has_no_charts_until_the_visualization_agent_runs():
    result = sql_result(*SEX_UNIT)
    assert result.presentation is not None and result.presentation.type == "table"
    assert result.presentations == []


def test_grouped_pie_is_downgraded_to_bar_and_keeps_series():
    final = charted(*SEX_UNIT, [{"type": "pie", "x_axis": "sex", "y_axis": "count", "color_series": "unit"}])
    assert final.presentation.type == "bar"
    assert final.presentation.color_series == "unit"


def test_heatmap_with_two_dimensions_is_kept():
    final = charted(
        *SEX_UNIT,
        [{"type": "heatmap", "x_axis": "sex", "y_axis": "count", "color_series": "unit", "title": "T"}],
    )
    assert final.presentation.type == "heatmap"
    assert final.presentations == [final.presentation]


def test_heatmap_without_two_categories_falls_back_to_a_table():
    cols, rows = SEX_UNIT
    final = charted(
        cols,
        rows[:2],
        [{"type": "heatmap", "x_axis": "sex", "y_axis": "count", "color_series": "unit"}],
    )
    assert final.presentation.type == "table"
    assert final.presentations == []


def test_duplicate_category_rows_fall_back_to_a_table():
    final = charted(
        ["sex", "count"],
        [{"sex": "Female", "count": 8}, {"sex": "Female", "count": 3}, {"sex": "Male", "count": 6}],
        [{"type": "bar", "x_axis": "sex", "y_axis": "count"}],
    )
    assert final.presentation.type == "table"


def test_truncated_data_is_a_table_and_the_model_is_not_called():
    agent = FakeVizAgent([{"type": "bar", "x_axis": "sex", "y_axis": "count"}])
    final = charted(
        ["sex", "count"],
        [{"sex": "Female", "count": 8}, {"sex": "Male", "count": 6}],
        agent=agent,
        truncated=True,
    )
    assert final.presentation.type == "table"
    assert agent.messages == []


def test_kaplan_meier_with_valid_grouped_steps():
    cols = ["followup_days", "survival", "group_name", "ci_low", "ci_high"]
    rows = []
    for g, curve in (("A", [(0, 1, 1, 1), (10, 0.9, 0.8, 0.97), (20, 0.7, 0.55, 0.82)]),
                     ("B", [(0, 1, 1, 1), (10, 0.8, 0.68, 0.89), (20, 0.6, 0.42, 0.74)])):
        rows += [dict(followup_days=t, survival=s, group_name=g, ci_low=lo, ci_high=hi) for t, s, lo, hi in curve]
    final = charted(
        cols,
        rows,
        [{"type": "kaplan_meier", "x_axis": "followup_days", "y_axis": "survival",
          "color_series": "group_name", "lower_bound": "ci_low", "upper_bound": "ci_high"}],
    )
    assert final.presentation.type == "kaplan_meier"
    assert final.presentation.lower_bound == "ci_low"


def test_kaplan_meier_rejects_increasing_survival_and_missing_baseline():
    spec = [{"type": "kaplan_meier", "x_axis": "time", "y_axis": "survival"}]
    rising = charted(["time", "survival"], [{"time": 0, "survival": 1.0}, {"time": 10, "survival": 1.1}], spec)
    no_baseline = charted(["time", "survival"], [{"time": 5, "survival": 1.0}, {"time": 10, "survival": 0.9}], spec)
    assert rising.presentation.type == "table"
    assert no_baseline.presentation.type == "table"


def test_forest_requires_valid_intervals_and_keeps_reference():
    final = charted(
        ["hazard_ratio", "subgroup", "ci_low", "ci_high"],
        [
            {"hazard_ratio": 1.8, "subgroup": "Older", "ci_low": 1.2, "ci_high": 2.6},
            {"hazard_ratio": 0.7, "subgroup": "Younger", "ci_low": 0.4, "ci_high": 0.9},
        ],
        [{"type": "forest", "x_axis": "hazard_ratio", "y_axis": "subgroup",
          "lower_bound": "ci_low", "upper_bound": "ci_high", "reference_value": 1, "log_scale": True}],
    )
    assert final.presentation.type == "forest"
    assert final.presentation.reference_value == 1 and final.presentation.log_scale is True


def test_hallucinated_columns_never_reach_the_chart():
    final = charted(
        ["sex", "count"],
        [{"sex": "Female", "count": 8}, {"sex": "Male", "count": 6}],
        [{"type": "line", "x_axis": "not_a_column", "y_axis": "also_missing"}],
    )
    assert final.presentation.type == "line"
    assert final.presentation.x_axis == "sex" and final.presentation.y_axis == "count"


def test_model_failure_falls_back_to_data_based_inference():
    final = charted(
        ["sex", "count"],
        [{"sex": "Female", "count": 8}, {"sex": "Male", "count": 6}],
        agent=FakeVizAgent(error=RuntimeError("model unavailable")),
    )
    assert final.presentation.type in {"bar", "line", "pie", "scatter"}
    assert final.presentation.x_axis == "sex"
    # The frontend re-ranks guesses by data shape; only a model's choice leads.
    assert final.presentation.source == "inferred"


def test_model_chosen_charts_are_marked_as_model_source():
    final = charted(
        ["sex", "count"],
        [{"sex": "Female", "count": 8}, {"sex": "Male", "count": 6}],
        [{"type": "horizontal_bar", "x_axis": "sex", "y_axis": "count"}],
    )
    assert final.presentation.source == "model"


def test_no_agent_uses_inference():
    result = sql_result(["sex", "count"], [{"sex": "F", "count": 1}, {"sex": "M", "count": 2}])
    assert visualize_result(None, result).presentation.type in {"bar", "line", "pie", "scatter"}


def test_model_choosing_no_chart_yields_a_table():
    final = charted(
        ["sex", "count"],
        [{"sex": "Female", "count": 8}, {"sex": "Male", "count": 6}],
        [{"type": "table"}],
    )
    assert final.presentation.type == "table"
    assert final.presentations == []


def test_metric_and_failed_results_pass_through_untouched():
    metric = sql_result(["n"], [{"n": 42}])
    assert visualize_result(FakeVizAgent(), metric) is metric
    failed = FinalResult(status="error", question="q", error="boom")
    assert visualize_result(FakeVizAgent(), failed) is failed


def test_at_most_three_charts():
    spec = {"type": "bar", "x_axis": "sex", "y_axis": "count"}
    final = charted(
        ["sex", "count"],
        [{"sex": "Female", "count": 8}, {"sex": "Male", "count": 6}],
        [spec, {**spec, "type": "line"}, {**spec, "type": "pie"}, {**spec, "type": "scatter"}],
    )
    assert len(final.presentations) <= 3


def test_the_model_never_receives_row_values():
    agent = FakeVizAgent([{"type": "bar", "x_axis": "sex", "y_axis": "count"}])
    charted(
        ["sex", "count"],
        [{"sex": "Zebulon-Secret", "count": 8}, {"sex": "Another-Private", "count": 6}],
        agent=agent,
    )
    assert agent.messages, "model should have been called"
    sent = agent.messages[0]
    assert "Zebulon-Secret" not in sent and "Another-Private" not in sent
    assert "result_profile" in sent and "sex" in sent
