"""A few groups with many measures is a summary table: the chart model is not asked (about 2,000 input tokens each time)."""
from viz_agent.profile import is_small_summary
from viz_agent.test.helpers import FakeVizAgent, charted, sql_result

COLUMNS = ["group", "patients", "mortality", "avg_sofa", "avg_los"]
FOUR = [
    {"group": "a", "patients": 5, "mortality": 0.0, "avg_sofa": 7.4, "avg_los": 4.4},
    {"group": "b", "patients": 33, "mortality": 6.06, "avg_sofa": 6.21, "avg_los": 5.15},
    {"group": "c", "patients": 27, "mortality": 18.52, "avg_sofa": 6.33, "avg_los": 6.07},
    {"group": "d", "patients": 1, "mortality": 100.0, "avg_sofa": 7.0, "avg_los": 3.0},
]


def test_few_rows_with_many_measures_is_a_summary_and_the_model_is_not_asked(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_VIZ_MODEL", "auto")  # the repo-level conftest sets "always" for the chart tests
    agent = FakeVizAgent([{"type": "heatmap", "x_axis": "group", "y_axis": "patients", "color_series": "mortality"}])
    final = charted(COLUMNS, FOUR, agent=agent)
    assert agent.messages == []
    assert final.presentation is not None  # still a table or a rule-based chart, never missing


def test_the_model_is_asked_for_a_longer_table_or_one_with_few_measures(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_VIZ_MODEL", "auto")
    monkeypatch.setenv("SECUREQUERY_VIZ_FILTER", "off")
    many = FOUR + [{"group": "e", "patients": 9, "mortality": 4.0, "avg_sofa": 6.0, "avg_los": 5.0}]
    agent = FakeVizAgent([{"type": "bar", "x_axis": "group", "y_axis": "patients"}])
    charted(COLUMNS, many, agent=agent)
    assert len(agent.messages) == 1
    few_measures = FakeVizAgent([{"type": "bar", "x_axis": "group", "y_axis": "patients"}])
    charted(["group", "patients", "mortality"], [{k: r[k] for k in ("group", "patients", "mortality")} for r in FOUR], agent=few_measures)
    assert len(few_measures.messages) == 1


def test_the_setting_forces_the_model(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_VIZ_MODEL", "always")
    agent = FakeVizAgent([{"type": "bar", "x_axis": "group", "y_axis": "patients"}])
    charted(COLUMNS, FOUR, agent=agent)
    assert len(agent.messages) == 1


def test_is_small_summary_rules():
    assert is_small_summary(sql_result(COLUMNS, FOUR).data)
    assert not is_small_summary(sql_result(COLUMNS, FOUR + [{**FOUR[0], 'group': 'e'}]).data)
    assert not is_small_summary(sql_result(COLUMNS, FOUR, truncated=True).data)
