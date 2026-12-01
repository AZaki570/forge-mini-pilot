"""Generated chart code (seaborn/plotly scripts): one test per chart kind, no code for tables/metrics/truncated data, injection safety for hostile names and values, and query mode re-running the SQL."""

import ast

import pytest

from sql_agent.state import ColumnDefinition, Presentation, QueryData
from viz_agent.codegen import build_scripts
from viz_agent.test.helpers import charted



def run_script(script: str):
    """Executes a generated script with fig.show() captured and returns the figure."""
    go = pytest.importorskip("plotly.graph_objects")
    captured = {}
    original = go.Figure.show
    go.Figure.show = lambda self, *a, **k: captured.setdefault("fig", self)
    try:
        exec(compile(script, "<generated>", "exec"), {"__name__": "generated"})
    finally:
        go.Figure.show = original
    return captured["fig"]


def data_for(columns, rows):
    return QueryData(
        columns=[ColumnDefinition(key=c, label=c, data_type="number" if isinstance(rows[0][c], (int, float)) else "string") for c in columns],
        rows=rows,
        row_count=len(rows),
    )


SEX = ["sex", "n", "unit"], [
    {"sex": "F", "n": 8, "unit": "A"},
    {"sex": "F", "n": 5, "unit": "B"},
    {"sex": "M", "n": 6, "unit": "A"},
    {"sex": "M", "n": 4, "unit": "B"},
]
PLAIN = ["sex", "n"], [{"sex": "F", "n": 13}, {"sex": "M", "n": 10}]
TIME = ["month", "n"], [{"month": f"2024-0{i}", "n": i * 3} for i in range(1, 6)]
XY = ["a", "b"], [{"a": float(i), "b": float(i * i)} for i in range(6)]
KM = ["t", "s", "lo", "hi"], [
    {"t": 0, "s": 1.0, "lo": 1.0, "hi": 1.0},
    {"t": 5, "s": 0.8, "lo": 0.7, "hi": 0.9},
    {"t": 9, "s": 0.5, "lo": 0.4, "hi": 0.6},
]
FOREST = ["hr", "variable", "lo", "hi"], [
    {"hr": 1.4, "variable": "age", "lo": 1.1, "hi": 1.8},
    {"hr": 0.8, "variable": "sex", "lo": 0.5, "hi": 1.2},
]


def figure(cols_rows, spec):
    final = charted(*cols_rows, [spec])
    chart = final.presentations[0]
    assert chart.python_code, chart
    return chart, run_script(chart.python_code)


def kinds(fig):
    return [t.type for t in fig.data]


def test_bar_plain_and_grouped():
    chart, fig = figure(PLAIN, {"type": "bar", "x_axis": "sex", "y_axis": "n"})
    assert chart.type == "bar" and kinds(fig) == ["bar"]
    _, fig = figure(SEX, {"type": "bar", "x_axis": "sex", "y_axis": "n", "color_series": "unit"})
    assert kinds(fig) == ["bar", "bar"] and fig.layout.barmode == "group"


def test_stacked_and_horizontal():
    _, fig = figure(SEX, {"type": "stacked_bar", "x_axis": "sex", "y_axis": "n", "color_series": "unit"})
    assert fig.layout.barmode == "stack"
    _, fig = figure(PLAIN, {"type": "horizontal_bar", "x_axis": "sex", "y_axis": "n"})
    assert fig.data[0].orientation == "h" and list(fig.data[0].y) == ["F", "M"]


def test_line_area_scatter_pie():
    _, fig = figure(TIME, {"type": "line", "x_axis": "month", "y_axis": "n"})
    assert kinds(fig) == ["scatter"] and fig.data[0].mode == "lines+markers"
    _, fig = figure(TIME, {"type": "area", "x_axis": "month", "y_axis": "n"})
    assert fig.data[0].fill == "tozeroy"
    _, fig = figure(XY, {"type": "scatter", "x_axis": "a", "y_axis": "b"})
    assert fig.data[0].mode == "markers"
    _, fig = figure(PLAIN, {"type": "pie", "x_axis": "sex", "y_axis": "n"})
    assert kinds(fig) == ["pie"]


def test_heatmap_is_a_pivot():
    _, fig = figure(SEX, {"type": "heatmap", "x_axis": "sex", "y_axis": "n", "color_series": "unit"})
    assert kinds(fig) == ["heatmap"] and fig.data[0].z.shape == (2, 2)


def test_sankey_links_source_to_target():
    _, fig = figure(SEX, {"type": "sankey", "x_axis": "sex", "y_axis": "n", "color_series": "unit"})
    assert kinds(fig) == ["sankey"] and len(fig.data[0].link.value) == 4
    # source and target values are separate nodes
    assert len(fig.data[0].node.label) == 4


def test_histogram_bars_touch():
    rows = [{"age": f"{a}-{a + 10}", "n": 5 + a} for a in range(20, 70, 10)]
    _, fig = figure((["age", "n"], rows), {"type": "histogram", "x_axis": "age", "y_axis": "n"})
    assert kinds(fig) == ["bar"] and fig.layout.bargap == 0


def test_kaplan_meier_steps_and_band():
    _, fig = figure(KM, {"type": "kaplan_meier", "x_axis": "t", "y_axis": "s", "lower_bound": "lo", "upper_bound": "hi"})
    assert len(fig.data) == 3
    assert fig.data[-1].line.shape == "hv" and list(fig.layout.yaxis.range) == [0, 1]


def test_forest_has_asymmetric_errors_and_reference_line():
    _, fig = figure(
        FOREST,
        {"type": "forest", "x_axis": "hr", "y_axis": "variable", "lower_bound": "lo", "upper_bound": "hi", "reference_value": 1, "log_scale": True},
    )
    assert kinds(fig) == ["scatter"] and fig.data[0].error_x.symmetric is False
    assert fig.layout.xaxis.type == "log" and len(fig.layout.shapes) == 1


def test_no_code_for_table_metric_or_truncated():
    final = charted(*PLAIN, [{"type": "bar", "x_axis": "sex", "y_axis": "n"}], truncated=True)
    assert all(p.python_code is None for p in [final.presentation, *final.presentations])
    for kind in ("table", "metric"):
        assert build_scripts(Presentation(type=kind), data_for(*PLAIN)) == {"plotly": None, "seaborn": None}


def test_inferred_charts_also_get_code():
    from viz_agent.test.helpers import sql_result
    from viz_agent import visualize_result

    final = visualize_result(None, sql_result(*TIME))
    assert final.presentations and all(p.python_code for p in final.presentations)
    run_script(final.presentations[0].python_code)


HOSTILE = [
    "a'b",
    "'''",
    '"""',
    "line\nbreak",
    "back\\slash",
    "x'); import os #",
    "naïve ünïcode ✓",
    "{curly} %s {0}",
]


@pytest.mark.parametrize("name", HOSTILE)
def test_hostile_names_and_values_cannot_inject(name, tmp_path):
    marker = tmp_path / "pwned"
    evil = f"__import__('pathlib').Path({str(marker)!r}).touch()"
    rows = [{name: v, "n": i + 1} for i, v in enumerate([name, evil, "ok"])]
    cols = [name, "n"]
    spec = {"type": "bar", "x_axis": name, "y_axis": "n", "title": name, "x_label": name}
    final = charted(cols, rows, [spec])
    code = final.presentations[0].python_code
    assert code
    ast.parse(code)  # always checked, even without plotly installed
    data_literal = code.split("pd.DataFrame(", 1)[1].split("\n\nX = ", 1)[0].rstrip(")")
    assert [r[name] for r in ast.literal_eval(data_literal)] == [name, evil, "ok"]
    pytest.importorskip("plotly")
    fig = run_script(code)
    assert not marker.exists()
    assert list(fig.data[0].x) == [name, evil, "ok"]


def test_python_code_is_in_the_api_payload_but_not_the_model_schema():
    import json

    from api.main import QueryResponse
    from viz_agent.state import VisualizationResponse

    final = charted(*PLAIN, [{"type": "bar", "x_axis": "sex", "y_axis": "n"}])
    payload = QueryResponse(result=final).model_dump(mode="json")
    assert payload["result"]["presentations"][0]["python_code"].startswith("# Generated by SecureQuery")
    assert "python_code" not in json.dumps(VisualizationResponse.model_json_schema())


# ---- Query mode: the script reads the cohort CSV and re-runs the verified SQL ----

import os  # noqa: E402
from contextlib import contextmanager  # noqa: E402

from sql_agent.result_builder import build_success_final_result  # noqa: E402
from viz_agent import visualize_result  # noqa: E402

COHORT = (
    "age,sex,unit,died\n"
    + "".join(
        f"{40 + i},{'F' if i % 2 else 'M'},{'A' if i % 3 else 'B'},{i % 2}\n" for i in range(30)
    )
)
SQL = "SELECT sex, unit, COUNT(*) AS n, AVG(age) AS mean_age\nFROM patients\nGROUP BY sex, unit\nORDER BY sex, unit"


@contextmanager
def in_dir(path):
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


def query_result(tmp_path, sql=SQL, specs=None):
    import duckdb
    import pandas as pd

    (tmp_path / "cohort.csv").write_text(COHORT)
    frame = pd.read_csv(tmp_path / "cohort.csv")
    con = duckdb.connect()
    con.register("patients", frame)
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    rows = [{c: (float(v) if hasattr(v, "is_finite") else v) for c, v in zip(cols, r)} for r in cur.fetchall()]
    result = build_success_final_result(
        question="q",
        sql=sql,
        tables_used=["patients"],
        execution={"status": "success", "columns": cols, "rows": rows, "row_count": len(rows), "truncated": False},
        generation={"answer_title": "T"},
    )
    from viz_agent.test.helpers import FakeVizAgent

    return visualize_result(
        FakeVizAgent(specs or [{"type": "bar", "x_axis": "sex", "y_axis": "n", "color_series": "unit"}]),
        result,
        cohort_file="/home/me/data/cohort.csv",
    ), rows


def test_query_mode_reads_the_csv_and_reruns_the_sql(tmp_path):
    final, rows = query_result(tmp_path)
    chart = final.presentations[0]
    for code in (chart.python_code, chart.python_code_seaborn):
        assert "pd.read_csv(COHORT_PATH)" in code and "con.execute(SQL).df()" in code
        assert "COHORT_PATH = 'cohort.csv'" in code  # directory stripped
        assert "{'sex'" not in code  # no embedded rows
        ast.parse(code)
    pytest.importorskip("plotly")
    with in_dir(tmp_path):
        fig = run_script(chart.python_code)
    got = sorted((t.name, list(t.x), list(t.y)) for t in fig.data)
    assert len(got) == 2
    assert sum(sum(t.y) for t in fig.data) == sum(r["n"] for r in rows)


def run_seaborn(code):
    matplotlib = pytest.importorskip("matplotlib")
    pytest.importorskip("seaborn")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    original = plt.show
    plt.show = lambda *a, **k: None
    ns: dict = {"__name__": "generated"}
    try:
        exec(compile(code, "<generated>", "exec"), ns)
    finally:
        plt.show = original
    return ns["fig"], ns["ax"]


def test_seaborn_script_runs_against_the_csv(tmp_path):
    final, _ = query_result(tmp_path)
    with in_dir(tmp_path):
        fig, ax = run_seaborn(final.presentations[0].python_code_seaborn)
    assert len(ax.patches) >= 4 and ax.get_title(loc="left") == final.presentations[0].title


SEABORN_CASES = [
    ("horizontal_bar", {"x_axis": "sex", "y_axis": "n"}, "SELECT sex, COUNT(*) AS n FROM patients GROUP BY sex"),
    ("stacked_bar", {"x_axis": "sex", "y_axis": "n", "color_series": "unit"}, SQL),
    ("line", {"x_axis": "age", "y_axis": "n"}, "SELECT age, COUNT(*) AS n FROM patients GROUP BY age ORDER BY age"),
    ("area", {"x_axis": "age", "y_axis": "n"}, "SELECT age, COUNT(*) AS n FROM patients GROUP BY age ORDER BY age"),
    ("scatter", {"x_axis": "age", "y_axis": "died"}, "SELECT age, died FROM patients"),
    ("pie", {"x_axis": "sex", "y_axis": "n"}, "SELECT sex, COUNT(*) AS n FROM patients GROUP BY sex"),
    ("heatmap", {"x_axis": "sex", "y_axis": "n", "color_series": "unit"}, SQL),
    (
        "forest",
        {"x_axis": "m", "y_axis": "sex", "lower_bound": "lo", "upper_bound": "hi", "reference_value": 1, "log_scale": True},
        "SELECT sex, AVG(age) AS m, AVG(age) - 1 AS lo, AVG(age) + 1 AS hi FROM patients GROUP BY sex",
    ),
    (
        "kaplan_meier",
        {"x_axis": "t", "y_axis": "s", "lower_bound": "lo", "upper_bound": "hi"},
        "SELECT age - 40 AS t, 1.0 - (age - 40) / 100.0 AS s, 1.0 - (age - 40) / 90.0 AS lo, 1.0 AS hi FROM patients ORDER BY age",
    ),
]


@pytest.mark.parametrize("kind,spec,sql", SEABORN_CASES, ids=[c[0] for c in SEABORN_CASES])
def test_every_kind_runs_in_both_libraries(tmp_path, kind, spec, sql):
    final, _ = query_result(tmp_path, sql, [{"type": kind, **spec}])
    chart = final.presentations[0]
    assert chart.type == kind and chart.python_code and chart.python_code_seaborn
    with in_dir(tmp_path):
        run_seaborn(chart.python_code_seaborn)
        pytest.importorskip("plotly")
        assert run_script(chart.python_code).data


def test_sql_with_awkward_characters_survives(tmp_path):
    sql = "SELECT sex, COUNT(*) AS \"n\\x\" FROM patients WHERE sex <> '\"\"\"' GROUP BY sex"
    final, _ = query_result(tmp_path, sql, [{"type": "bar", "x_axis": "sex", "y_axis": "n\\x"}])
    code = final.presentations[0].python_code
    ast.parse(code)
    assert ast.literal_eval(code.split("SQL = ", 1)[1].split("\n\ncon = ", 1)[0]) == sql.strip("\n")


def test_data_fix_note_and_embedded_fallback(tmp_path):
    from viz_agent.test.helpers import FakeVizAgent, sql_result

    result = sql_result(*PLAIN)
    fixed = visualize_result(
        FakeVizAgent([{"type": "bar", "x_axis": "sex", "y_axis": "n"}]),
        result,
        cohort_file="c.csv",
        fix_steps=[{"action": "rename", "column": "sex", "detail": {"from": "f", "to": "F"}}],
    )
    assert "1 data fix(es) you approved" in fixed.presentations[0].python_code
    assert "patients.loc[patients['sex'].astype(str) == 'f', 'sex'] = 'F'" in fixed.presentations[0].python_code
    embedded = visualize_result(FakeVizAgent([{"type": "bar", "x_axis": "sex", "y_axis": "n"}]), result)
    assert "result rows are embedded" in embedded.presentations[0].python_code


def test_simple_results_skip_the_chart_model_and_use_the_rules(monkeypatch):
    from viz_agent.test.helpers import FakeVizAgent, sql_result
    from viz_agent import visualize_result

    monkeypatch.setenv("SECUREQUERY_VIZ_MODEL", "auto")
    agent = FakeVizAgent([{"type": "pie", "x_axis": "sex", "y_axis": "n"}])
    final = visualize_result(agent, sql_result(*PLAIN))
    assert agent.messages == []  # the model was not asked
    assert final.presentations and final.presentations[0].source == "inferred"

    # Three columns (a label, a number and a series) still go to the model.
    asked = FakeVizAgent([{"type": "bar", "x_axis": "sex", "y_axis": "n", "color_series": "unit"}])
    visualize_result(asked, sql_result(*SEX))
    assert len(asked.messages) == 1

    monkeypatch.setenv("SECUREQUERY_VIZ_MODEL", "always")
    always = FakeVizAgent([{"type": "bar", "x_axis": "sex", "y_axis": "n"}])
    visualize_result(always, sql_result(*PLAIN))
    assert len(always.messages) == 1


def test_chart_code_can_be_left_out_and_built_on_request():
    from viz_agent.test.helpers import FakeVizAgent, sql_result
    from viz_agent import visualize_result

    final = visualize_result(FakeVizAgent([{"type": "bar", "x_axis": "sex", "y_axis": "n"}]), sql_result(*PLAIN),
                             code_on_demand=True)
    chart = final.presentations[0]
    assert chart.code_on_demand is True and chart.python_code is None and chart.python_code_seaborn is None
    # The same spec still produces code when it is asked for.
    scripts = build_scripts(chart, data_for(*PLAIN), sql="SELECT 1", cohort_file=None, fix_steps=None)
    assert scripts["plotly"].startswith("# Generated by SecureQuery")
    # Without a code request nothing is attached at all (scoped answers).
    none = visualize_result(FakeVizAgent([{"type": "bar", "x_axis": "sex", "y_axis": "n"}]), sql_result(*PLAIN), with_code=False)
    assert none.presentations[0].python_code is None and not none.presentations[0].code_on_demand
