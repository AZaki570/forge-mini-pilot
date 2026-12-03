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


def test_id_text_matches_float_typed_ids():
    import pandas as pd
    from api.main import _id_text

    assert list(_id_text(pd.Series([12.0, 13.0, float("nan")])))[:2] == ["12", "13"]
    assert list(_id_text(pd.Series([" a ", "b"]))) == ["a", "b"]


