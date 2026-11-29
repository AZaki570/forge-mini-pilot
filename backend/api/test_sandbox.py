"""Tests for the read-only SQL sandbox route: allowed statements, rejected statements, error messages and the row cap.
"""
import pandas as pd
import pytest
from fastapi import HTTPException

from api import main
from api.main import (
    MountedDataset,
    SandboxRunRequest,
    dataset_schema,
    sandbox_run,
)
from forge.prep import ColumnInfo


@pytest.fixture(autouse=True)
def mounted_dataset():
    frame = pd.DataFrame(
        {"age": [40, 55, 70, 82], "sex": ["F", "M", "F", "M"], "died": [0, 0, 1, 1]}
    )
    info = {
        "age": ColumnInfo("age", "patient", "integer", "years", "Age at admission"),
    }
    main._datasets["sbx"] = MountedDataset(frame, pd.DataFrame(), info)
    yield
    main._datasets.pop("sbx", None)


def run(sql, **kw):
    return sandbox_run(SandboxRunRequest(dataset_id="sbx", sql=sql, **kw))


def test_runs_select():
    r = run("SELECT sex, COUNT(*) AS n FROM patients GROUP BY sex ORDER BY sex")
    assert r.status == "success"
    assert r.columns == ["sex", "n"]
    assert r.rows == [{"sex": "F", "n": 2}, {"sex": "M", "n": 2}]
    assert r.truncated is False
    assert r.elapsed_ms >= 0


def test_allows_union_and_cte():
    u = run("SELECT age FROM patients WHERE age < 50 UNION ALL SELECT age FROM patients WHERE age > 80")
    assert u.status == "success", u.error
    assert sorted(x["age"] for x in u.rows) == [40, 82]
    c = run("WITH old AS (SELECT * FROM patients WHERE age > 60) SELECT COUNT(*) AS n FROM old")
    assert c.status == "success", c.error
    assert c.rows == [{"n": 2}]


def test_agent_validator_still_rejects_union():
    from sql_agent.validator import validate_sql

    assert not validate_sql("SELECT 1 FROM patients UNION SELECT 2 FROM patients")["valid"]


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE patients",
        "INSERT INTO patients VALUES (1, 'F', 0)",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM other_table",
        "SELECT 1; SELECT 2",
        "COPY patients TO '/tmp/x.csv'",
    ],
)
def test_rejects_unsafe_sql(sql):
    r = run(sql)
    assert r.status == "error"
    assert r.rows == []


def test_real_error_message_is_exposed():
    r = run("SELECT age / 'abc' FROM patients")
    assert r.status == "error"
    assert "Query execution failed (" not in r.error


def test_row_cap_marks_truncated():
    r = run("SELECT * FROM patients", max_rows=2)
    assert r.row_count == 2 and r.truncated is True


def test_unknown_dataset_is_404():
    with pytest.raises(HTTPException) as exc:
        sandbox_run(SandboxRunRequest(dataset_id="nope", sql="SELECT 1"))
    assert exc.value.status_code == 404


def test_schema_lists_columns_and_types():
    s = dataset_schema("sbx")
    assert s.table_name == "patients" and s.row_count == 4
    assert [c.name for c in s.columns] == ["age", "sex", "died"]
    assert s.columns[0].type.upper().startswith(("BIGINT", "INTEGER"))
    assert s.columns[0].description == "Age at admission"


def test_runaway_query_is_interrupted(monkeypatch):
    from sql_agent.tools import execution

    monkeypatch.setattr(execution, "SANDBOX_TIMEOUT_SECONDS", 0.5)
    big = pd.DataFrame({"k": range(3000)})
    main._datasets["sbx"] = MountedDataset(big, pd.DataFrame(), {})
    r = run(
        "SELECT COUNT(*) FROM patients a, patients b, patients c "
        "WHERE (a.k * b.k + c.k) % 7 = 3"
    )
    assert r.status == "error"
    assert "stopped" in r.error.lower()


def test_visualization_scripts_use_the_mounted_cohort_file(monkeypatch):
    from sql_agent.result_builder import build_success_final_result

    monkeypatch.setattr(main, "create_visualization_agent", lambda **_: (_ for _ in ()).throw(RuntimeError("no model")))
    mounted = MountedDataset(
        pd.DataFrame({"sex": ["F", "M"]}), pd.DataFrame(), {}, cohort_file_name="my cohort.csv", fix_steps=[{"action": "set_missing", "column": "sex", "detail": {"values": ["?"]}}]
    )
    sql = "SELECT sex, COUNT(*) AS n FROM patients GROUP BY sex ORDER BY sex"
    result = build_success_final_result(
        question="q",
        sql=sql,
        tables_used=["patients"],
        execution={
            "status": "success",
            "columns": ["sex", "n"],
            "rows": [{"sex": "F", "n": 1}, {"sex": "M", "n": 1}],
            "row_count": 2,
            "truncated": False,
        },
        generation={"answer_title": "T"},
    )
    out = main._run_visualization_agent(result, mounted)
    chart = out.presentations[0]
    # The response leaves the scripts out; they are built when the Python tab asks for them.
    assert chart.code_on_demand and chart.python_code is None
    from api.main import VizCodeRequest, viz_code

    monkeypatch.setitem(main._datasets, "viz", mounted)
    built = viz_code(VizCodeRequest(dataset_id="viz", sql=sql, presentation=chart.model_dump(mode="json")))
    assert "COHORT_PATH = 'my cohort.csv'" in built.python_code
    assert "1 data fix(es) you approved" in built.python_code_seaborn


def test_generated_script_reproduces_the_app_result_after_mount_fixes(tmp_path, monkeypatch):
    """Padded header, a sentinel and a case-variant value, fixed on import: the script must agree."""
    pytest.importorskip("plotly")
    from api.main import MountRequest, mount_dataset
    from sql_agent.result_builder import build_success_final_result
    from sql_agent.tools.execution import run_sandbox_sql
    from viz_agent import visualize_result
    from viz_agent.test.helpers import FakeVizAgent

    raw = "patient_id, age ,grp\n" + "".join(
        f"P{i},{999 if i == 3 else 40 + i},{'a' if i % 3 == 0 else ('A' if i % 3 == 1 else 'B')}\n" for i in range(12)
    )
    raw = raw.replace(" age ", " age")  # padded header, as exported by some tools
    dictionary = (
        "variable,level,type,units_or_values,description\n"
        "patient_id,patient,categorical,id,Patient\n"
        "age,patient,integer,0-120,Age\n"
        "grp,patient,categorical,A;B,Group\n"
    )
    (tmp_path / "raw cohort.csv").write_text(raw)
    first = mount_dataset(MountRequest(dataset_id="fx", cohort_file_name="raw cohort.csv", cohort_csv=raw, dictionary_csv=dictionary))
    assert first.confirmation_required
    ids = [i.id for i in first.issues]
    assert any(":rename:" in i for i in ids) and any(":sentinel" in i for i in ids)
    mount_dataset(
        MountRequest(
            dataset_id="fx",
            cohort_file_name="raw cohort.csv",
            cohort_csv=raw,
            dictionary_csv=dictionary,
            confirm_issues=True,
            accepted_issue_ids=ids,
        )
    )
    mounted = main._datasets.pop("fx")
    assert mounted.fix_steps

    sql = "SELECT grp, COUNT(*) AS n, AVG(age) AS mean_age FROM patients GROUP BY grp ORDER BY grp"
    app = run_sandbox_sql(mounted.frame, mounted.dictionary, sql)
    assert app["status"] == "success", app
    result = build_success_final_result(
        question="q", sql=sql, tables_used=["patients"], execution=app, generation={"answer_title": "T"}
    )
    out = visualize_result(
        FakeVizAgent([{"type": "bar", "x_axis": "grp", "y_axis": "n"}]),
        result,
        cohort_file=mounted.cohort_file_name,
        fix_steps=mounted.fix_steps,
    )
    code = out.presentations[0].python_code
    import os

    old = os.getcwd()
    os.chdir(tmp_path)
    try:
        ns: dict = {"__name__": "generated"}
        import plotly.graph_objects as go

        original = go.Figure.show
        go.Figure.show = lambda self, *a, **k: None
        try:
            exec(compile(code, "<generated>", "exec"), ns)
        finally:
            go.Figure.show = original
    finally:
        os.chdir(old)
    got = ns["df"].to_dict(orient="records")
    assert got == app["rows"]


def test_viz_run_endpoint_returns_png_and_maps_errors():
    pytest.importorskip("seaborn")
    import base64

    from api.main import VizRunRequest, viz_run

    spec = {"type": "bar", "x_axis": "sex", "y_axis": "n"}
    sql = "SELECT sex, COUNT(*) AS n FROM patients GROUP BY sex"
    ok = viz_run(VizRunRequest(dataset_id="sbx", library="seaborn", sql=sql, presentation=spec))
    assert base64.b64decode(ok.image_base64).startswith(b"\x89PNG")
    with pytest.raises(HTTPException) as bad:
        viz_run(VizRunRequest(dataset_id="sbx", library="seaborn", sql="DROP TABLE patients", presentation=spec))
    assert bad.value.status_code == 422
    with pytest.raises(HTTPException) as missing:
        viz_run(VizRunRequest(dataset_id="nope", library="seaborn", sql=sql, presentation=spec))
    assert missing.value.status_code == 404


# ---- Patient-scoped queries: the server filters the frame, the model never gets the ID ----


def _cohort(monkeypatch):
    from types import SimpleNamespace

    from sql_agent.result_builder import build_success_final_result

    frame = pd.DataFrame(
        {"patient_id": ["P1", "P1", "P1", "P2", "P2"], "hr": [70, 75, 80, 90, 95]}
    )
    main._datasets["sbx"] = MountedDataset(frame, pd.DataFrame(), {})
    seen: dict = {}

    def fake_ask(workflow, question, **kw):
        import duckdb

        seen.update(kw)
        con = duckdb.connect()
        con.register("patients", kw["dataset"])
        cur = con.execute("SELECT COUNT(*) AS n FROM patients")
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        result = build_success_final_result(
            question=question,
            sql="SELECT COUNT(*) AS n FROM patients",
            tables_used=["patients"],
            execution={"status": "success", "columns": cols, "rows": rows, "row_count": 1, "truncated": False},
            generation={"answer_title": "T"},
        )
        return SimpleNamespace(result=result)

    monkeypatch.setattr(main, "ask_agent", fake_ask)
    monkeypatch.setattr(main, "create_sql_workflow", lambda **_: object())
    # The cross-check has its own tests; here the SQL agent's result passes straight through.
    monkeypatch.setattr(main, "get_active_model_provider", lambda: "azure")
    monkeypatch.setattr(main, "get_model_selection_status", lambda provider=None: {"configured": True, "missing": []})
    monkeypatch.setattr(main, "checker_llm", lambda provider: None)
    monkeypatch.setattr(main, "make_checker", lambda llm: None)
    monkeypatch.setattr(
        main, "cross_check", lambda question, *, frame, dictionary, run_sql_agent, checker, **_: run_sql_agent(None)
    )
    return seen


def _ask(scope=None):
    from api.main import QueryRequest, QueryScope, _query

    return _query(QueryRequest(dataset_id="sbx", question="how many rows?", scope=QueryScope(**scope) if scope else None))


def test_scoped_query_sees_only_that_patients_rows(monkeypatch):
    seen = _cohort(monkeypatch)
    assert _ask().result.data.rows == [{"n": 5}]
    assert "scope_note" in seen and seen["scope_note"] is None
    scoped = _ask({"column": "patient_id", "id": "P1"})
    assert scoped.result.data.rows == [{"n": 3}]
    assert seen["scope_note"] and "P1" not in seen["scope_note"]
    assert len(main._datasets["sbx"].frame) == 5  # the mounted cohort is untouched


def test_scoped_results_carry_no_python_code_and_no_model_profile(monkeypatch):
    _cohort(monkeypatch)
    created = []
    monkeypatch.setattr(main, "create_visualization_agent", lambda **kw: created.append(kw) or object())
    out = _ask({"column": "patient_id", "id": "P2"})
    assert not created  # no data profile is ever built for the viz model
    for p in [out.result.presentation, *out.result.presentations]:
        if p is not None:
            assert p.python_code is None and p.python_code_seaborn is None


def test_scope_errors(monkeypatch):
    _cohort(monkeypatch)
    with pytest.raises(HTTPException) as unknown_id:
        _ask({"column": "patient_id", "id": "nope"})
    assert unknown_id.value.status_code == 404
    with pytest.raises(HTTPException) as unknown_col:
        _ask({"column": "nope", "id": "P1"})
    assert unknown_col.value.status_code == 422


def test_float_typed_ids_match_their_string_form(monkeypatch):
    _cohort(monkeypatch)
    main._datasets["sbx"] = MountedDataset(
        pd.DataFrame({"patient_id": [1001, 1001, 1002], "hr": [1, 2, 3]}), pd.DataFrame(), {}
    )
    assert _ask({"column": "patient_id", "id": "1001"}).result.data.rows == [{"n": 2}]


def test_response_echoes_the_scope_it_applied(monkeypatch):
    _cohort(monkeypatch)
    assert _ask().scope is None
    echoed = _ask({"column": "patient_id", "id": "P1"}).scope
    assert echoed is not None and (echoed.column, echoed.id) == ("patient_id", "P1")


def test_viz_code_follows_the_requested_chart_type():
    from api.main import VizCodeRequest, viz_code

    sql = "SELECT sex, COUNT(*) AS n FROM patients GROUP BY sex ORDER BY sex"
    spec = {"type": "bar", "x_axis": "sex", "y_axis": "n"}
    bar = viz_code(VizCodeRequest(dataset_id="sbx", sql=sql, presentation=spec))
    pie = viz_code(VizCodeRequest(dataset_id="sbx", sql=sql, presentation={**spec, "type": "pie"}))
    horizontal = viz_code(VizCodeRequest(dataset_id="sbx", sql=sql, presentation={**spec, "type": "horizontal_bar"}))
    assert "fig.add_bar(" in bar.python_code and "add_pie" not in bar.python_code
    assert "fig.add_pie(" in pie.python_code and "ax.pie(" in pie.python_code_seaborn
    assert 'orientation="h"' in horizontal.python_code
    assert len({bar.python_code, pie.python_code, horizontal.python_code}) == 3
    with pytest.raises(HTTPException) as bad:  # heatmap needs a second dimension this result lacks
        viz_code(VizCodeRequest(dataset_id="sbx", sql=sql, presentation={**spec, "type": "heatmap"}))
    assert bad.value.status_code == 422
    with pytest.raises(HTTPException) as missing:
        viz_code(VizCodeRequest(dataset_id="nope", sql=sql, presentation=spec))
    assert missing.value.status_code == 404


def test_id_text_matches_float_typed_ids():
    import pandas as pd
    from api.main import _id_text

    assert list(_id_text(pd.Series([12.0, 13.0, float("nan")])))[:2] == ["12", "13"]
    assert list(_id_text(pd.Series([" a ", "b"]))) == ["a", "b"]


def test_explain_failure_handles_empty_module_name():
    from viz_agent.runner import _explain_failure

    assert "missing" in _explain_failure("ModuleNotFoundError: No module named")
    assert "plotly" in _explain_failure("ModuleNotFoundError: No module named 'plotly'")
