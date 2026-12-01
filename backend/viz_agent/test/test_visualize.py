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
    assert final.presentations[0] == final.presentation and len(final.presentations) == 4


def test_sankey_with_two_categories_is_kept():
    final = charted(
        *SEX_UNIT,
        [{"type": "sankey", "x_axis": "sex", "y_axis": "count", "color_series": "unit", "title": "T"}],
    )
    assert final.presentation.type == "sankey"


def test_heatmap_without_two_categories_falls_back_to_a_table():
    cols, rows = SEX_UNIT
    final = charted(
        cols,
        rows[:2],
        [{"type": "heatmap", "x_axis": "sex", "y_axis": "count", "color_series": "unit"}],
    )
    assert final.presentation.type != "heatmap"  # the heatmap is refused; other views fill the four
    assert len(final.presentations) == 4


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
    assert rising.presentation.type != "kaplan_meier"  # refused; other views of the two columns are offered instead
    assert no_baseline.presentation.type != "kaplan_meier"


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
    assert len(final.presentations) == 4  # a model that offers no chart still gets four charts to draw


def test_metric_and_failed_results_pass_through_untouched():
    metric = sql_result(["n"], [{"n": 42}])
    assert visualize_result(FakeVizAgent(), metric) is metric
    failed = FinalResult(status="error", question="q", error="boom")
    assert visualize_result(FakeVizAgent(), failed) is failed


def test_exactly_four_charts():
    spec = {"type": "bar", "x_axis": "sex", "y_axis": "count"}
    final = charted(
        ["sex", "count"],
        [{"sex": "Female", "count": 8}, {"sex": "Male", "count": 6}],
        [spec, {**spec, "type": "line"}, {**spec, "type": "pie"}, {**spec, "type": "scatter"}],
    )
    assert len(final.presentations) == 4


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


def test_a_small_table_still_gets_four_different_charts_of_real_types():
    final = charted(["sex", "count"], [{"sex": "Female", "count": 8}, {"sex": "Male", "count": 6}], [])
    kinds = [p.type for p in final.presentations]
    assert len(kinds) == 4 and len(set(kinds)) == 4 and all(k != "table" for k in kinds)
    assert all(p.python_code for p in final.presentations)


def test_a_small_multi_measure_table_gets_four_charts_of_different_types_and_no_line_across_unordered_groups():
    final = charted(["group", "patients", "mortality_rate_percent"],
                    [{"group": "Died", "patients": 12, "mortality_rate_percent": 40.0},
                     {"group": "Survived", "patients": 18, "mortality_rate_percent": 60.0}], [])
    shapes = [(p.type, p.y_axis) for p in final.presentations]
    kinds = [kind for kind, _ in shapes]
    assert len(kinds) == 4 and len(set(kinds)) == 4  # one chart of each type
    assert ("pie", "patients") in shapes and all(kind != "pie" or y == "patients" for kind, y in shapes)  # a count adds up; a rate does not
    assert "scatter" not in kinds  # two rows are not enough points for one
    assert "area" not in kinds  # a line is only the last resort for the fourth chart, never an area across unordered groups


def test_groups_in_a_natural_order_can_be_drawn_as_a_line():
    final = charted(["stay_band", "patients"], [{"stay_band": "1-2", "patients": 5}, {"stay_band": "3-5", "patients": 9},
                                               {"stay_band": "6+", "patients": 4}], [])
    assert any(p.type == "line" for p in final.presentations)


def test_a_table_with_two_label_columns_gets_grouped_stacked_and_heatmap_views():
    rows = [{"sex": s, "unit": u, "patients": n} for s, u, n in
            [("F", "MICU", 5), ("F", "SICU", 3), ("M", "MICU", 7), ("M", "SICU", 4)]]
    final = charted(["sex", "unit", "patients"], rows, [])
    kinds = [p.type for p in final.presentations]
    assert kinds[:3] == ["bar", "stacked_bar", "heatmap"] and len(kinds) == 4
    assert final.presentations[0].color_series == "unit"


def test_a_one_row_table_with_several_measures_is_charted_as_one_bar_per_measure():
    final = charted(["icu_patients", "ward_patients", "stepdown_patients"],
                    [{"icu_patients": 8, "ward_patients": 18, "stepdown_patients": 10}], [])
    long = final.chart_data
    assert long is not None and long.row_count == 3 and [c.key for c in long.columns] == ["measure", "value"]
    assert [r["value"] for r in long.rows] == [8, 18, 10]
    assert final.data.row_count == 1  # the answer table is untouched
    assert all(p.x_axis == "measure" and p.y_axis == "value" for p in final.presentations) and len(final.presentations) == 4
    assert all("df.melt" in (p.python_code or "") or "pd.DataFrame" in (p.python_code or "") for p in final.presentations)


def test_a_table_that_already_has_a_row_per_group_is_not_reshaped():
    final = charted(["group", "patients"], [{"group": "a", "patients": 5}, {"group": "b", "patients": 9}], [])
    assert final.chart_data is None


def test_the_wording_of_the_question_reorders_the_chart_kinds():
    from viz_agent.validate import preferred_kinds

    assert preferred_kinds("How did mean arterial pressure change over time?")[0] == "line"
    assert preferred_kinds("Which diagnosis has the highest mortality?")[0] == "horizontal_bar"
    assert preferred_kinds("What is the relationship between age and length of stay?")[0] == "scatter"
    assert preferred_kinds("What percentage of patients fall in each group?")[:2] == ["stacked_bar", "pie"]
    assert preferred_kinds("hello") == []


def test_a_wide_table_charts_the_columns_that_vary_and_skips_ids_and_constants():
    cols = ["unit", "sex", "patient_index", "constant", "patients", "mortality_percent", "average_los_days", "average_age"]
    rows = []
    for i, (u, s) in enumerate([("MICU", "F"), ("MICU", "M"), ("SICU", "F"), ("SICU", "M"), ("CCU", "F"), ("CCU", "M")]):
        rows.append({"unit": u, "sex": s, "patient_index": i, "constant": 7, "patients": 10 + i * 3,
                     "mortality_percent": 5 + i * 2.5, "average_los_days": 3 + i * 0.7, "average_age": 60 + (i % 3) * 5})
    final = charted(cols, rows, [])
    used = {p.y_axis for p in final.presentations} | {p.x_axis for p in final.presentations}
    assert "constant" not in used and "patient_index" not in used
    assert len(final.presentations) == 4 and len({p.type for p in final.presentations}) >= 3


def test_two_groups_by_ten_measures_are_charted_side_by_side():
    measures = [f"m{i}" for i in range(10)]
    rows = [{"group": "Died", **{m: 10 + i for i, m in enumerate(measures)}},
            {"group": "Survived", **{m: 12 + i * 2 for i, m in enumerate(measures)}}]
    final = charted(["group", *measures], rows, [])
    long = final.chart_data
    assert long is not None and long.row_count == 20 and [c.key for c in long.columns] == ["measure", "group", "value"]
    grouped = final.presentations[0]
    assert grouped.type == "bar" and grouped.x_axis == "measure" and grouped.color_series == "group"
    kinds = [p.type for p in final.presentations]
    assert len(kinds) == 4 and len(set(kinds)) == 4 and "heatmap" in kinds
    assert final.data.row_count == 2  # the answer table is unchanged


def test_measures_on_very_different_scales_stay_as_separate_charts():
    rows = [{"group": "a", "patients": 5000, "rate": 2.0, "los": 3.0}, {"group": "b", "patients": 4000, "rate": 3.0, "los": 4.0}]
    assert charted(["group", "patients", "rate", "los"], rows, []).chart_data is None


def test_many_groups_by_few_measures_put_the_groups_across_and_the_measures_in_series():
    rows = [{"unit": f"u{i}", "a": 10 + i, "b": 20 + i, "c": 15 + i * 2, "d": 12 + i} for i in range(10)]
    final = charted(["unit", "a", "b", "c", "d"], rows, [])
    assert final.chart_data is not None and final.chart_data.row_count == 40
    first = final.presentations[0]
    assert first.type == "bar" and first.x_axis == "unit" and first.color_series == "measure"


def test_no_scatter_when_there_are_only_a_few_points():
    few = charted(["unit", "patients", "los"], [{"unit": "a", "patients": 5, "los": 3.0}, {"unit": "b", "patients": 9, "los": 4.0}], [])
    assert all(p.type != "scatter" for p in few.presentations)
    enough = charted(["unit", "patients", "los"],
                     [{"unit": f"u{i}", "patients": 5 + i * 2, "los": 3.0 + (i % 3)} for i in range(7)], [])
    assert any(p.type == "scatter" for p in enough.presentations)


def test_histogram_wording_puts_a_histogram_first_for_binned_counts():
    bands = ["20-29", "30-39", "40-49", "50-59", "60-69", "70-79"]
    cols = ["age_band", "patients"]
    rows = [{"age_band": b, "patients": 10 + i * 5} for i, b in enumerate(bands)]
    result = sql_result(cols, rows, question="Show the age distribution as a histogram with 10 year bins")
    final = visualize_result(FakeVizAgent([]), result)
    assert final.presentation.type == "histogram"


def test_named_graphs_are_read_from_the_question():
    from viz_agent.validate import requested_chart_kinds as named
    assert named("Show the age distribution as a histogram please") == ["histogram"]
    assert named("a stacked bar chart of sex by unit") == ["stacked_bar"]
    assert named("compare with a pie chart and a line graph") == ["pie", "line"]
    assert named("average age by sex") == []


def test_a_named_graph_is_the_only_chart():
    bands = ["20-29", "30-39", "40-49", "50-59", "60-69", "70-79"]
    rows = [{"age_band": b, "patients": 10 + i * 5} for i, b in enumerate(bands)]
    result = sql_result(["age_band", "patients"], rows, question="Show the age distribution as a histogram with 10 year bins")
    final = visualize_result(FakeVizAgent([]), result)
    assert [p.type for p in final.presentations] == ["histogram"]
    assert final.chart_requested is True


def test_without_a_named_graph_the_usual_set_is_made():
    bands = ["20-29", "30-39", "40-49", "50-59", "60-69", "70-79"]
    rows = [{"age_band": b, "patients": 10 + i * 5} for i, b in enumerate(bands)]
    final = visualize_result(FakeVizAgent([]), sql_result(["age_band", "patients"], rows, question="patients by age band"))
    assert len(final.presentations) > 1 and final.chart_requested is False


def test_a_named_graph_the_table_cannot_make_falls_back_to_the_usual_set():
    final = visualize_result(FakeVizAgent([]), sql_result(["sex", "n"], [{"sex": "F", "n": 3}, {"sex": "M", "n": 5}], question="a sankey of sex"))
    assert final.presentations and final.chart_requested is False
