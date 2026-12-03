"""The visualization agent as wired into the API: it runs after the SQL agent, and a construction failure or crash never fails the query."""

import api.main as main
from viz_agent.test.helpers import FakeVizAgent, sql_result

ROWS = [{"sex": "Female", "count": 8}, {"sex": "Male", "count": 6}]


def test_visualization_runs_after_sql_and_uses_the_agent_choice(monkeypatch):
    agent = FakeVizAgent([{"type": "horizontal_bar", "x_axis": "sex", "y_axis": "count"}])
    monkeypatch.setattr(main, "create_visualization_agent", lambda **_: agent)
    out = main._run_visualization_agent(sql_result(["sex", "count"], ROWS))
    assert out.presentation.type == "horizontal_bar"
    assert len(agent.messages) == 1


def test_viz_agent_construction_failure_still_returns_a_chart(monkeypatch):
    def boom(**_):
        raise ValueError("Azure OpenAI configuration is incomplete")

    monkeypatch.setattr(main, "create_visualization_agent", boom)
    out = main._run_visualization_agent(sql_result(["sex", "count"], ROWS))
    assert out.status == "success"
    assert out.presentation.type in {"bar", "line", "pie", "scatter"}


def test_viz_crash_never_fails_the_query(monkeypatch):
    monkeypatch.setattr(main, "create_visualization_agent", lambda **_: object())
    monkeypatch.setattr(main, "visualize_result", lambda *_: (_ for _ in ()).throw(RuntimeError("x")))
    result = sql_result(["sex", "count"], ROWS)
    assert main._run_visualization_agent(result) is result
