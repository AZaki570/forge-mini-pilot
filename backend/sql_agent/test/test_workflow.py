"""Tests for the writer workflow graph: generate, verify, execute and finalize, its retries and its routing."""
from unittest.mock import MagicMock

from sql_agent.state import SQLResponse
from sql_agent.workflow import (
    build_sql_workflow,
    route_after_execute,
    route_after_generate,
    route_after_verify,
    _clear_pipeline_state,
)


VALID_SQL = (
    "SELECT sex, AVG(age_years) AS avg_age FROM "
    "(SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex"
)
UNSAFE_SQL = "DROP TABLE patients"


def _success_response(sql: str = VALID_SQL) -> SQLResponse:
    return SQLResponse(
        query="test question",
        status="success",
        sql=sql,
        tables_used=["patients"],
        error=None,
        clarification_question=None,
    )


def _mock_generator(responses: list[SQLResponse]):
    agent = MagicMock()
    queue = list(responses)

    def invoke(_input, config=None):
        if queue:
            response = queue.pop(0)
        else:
            response = responses[-1]
        return {"structured_response": response}

    agent.invoke.side_effect = invoke
    return agent


def test_happy_path_single_attempt():
    workflow = build_sql_workflow(_mock_generator([_success_response()]))
    state = workflow.invoke({"question": "avg age by gender", "attempts": 0})

    assert state["attempts"] == 1
    final = state["final_response"]
    assert final.status == "success"
    assert final.metadata is not None
    assert final.metadata.sql == VALID_SQL
    assert final.data is not None
    assert final.data.row_count >= 1
    assert final.metadata.verified is True
    assert state["execution_results"]["status"] == "success"


def test_invalid_sql_triggers_regeneration(monkeypatch):
    calls: list[str] = []
    original = __import__(
        "sql_agent.validator", fromlist=["validate_sql"]
    ).validate_sql

    def counting_validate(sql: str):
        calls.append(sql)
        return original(sql)

    monkeypatch.setattr("sql_agent.workflow.validate_sql", counting_validate)

    workflow = build_sql_workflow(
        _mock_generator(
            [
                _success_response(UNSAFE_SQL),
                _success_response(VALID_SQL),
            ]
        )
    )
    state = workflow.invoke({"question": "avg age by gender", "attempts": 0})

    assert state["attempts"] == 2
    assert state["final_response"].status == "success"
    assert len(calls) >= 2


def test_execution_failure_triggers_regeneration(monkeypatch):
    attempts = {"count": 0}

    def flaky_execute(sql, max_rows=100):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return {"status": "error", "stage": "execution", "error": "boom"}
        from sql_agent.tools.execution import run_sql

        return run_sql(sql, max_rows=max_rows)

    monkeypatch.setattr(
        "sql_agent.workflow.execute_validated_sql",
        flaky_execute,
    )

    workflow = build_sql_workflow(
        _mock_generator([_success_response(), _success_response(VALID_SQL + " LIMIT 50")])
    )
    state = workflow.invoke({"question": "avg age by gender", "attempts": 0})

    assert state["attempts"] == 2
    assert state["final_response"].status == "success"


def test_verify_called_once_per_attempt(monkeypatch):
    validate_calls: list[str] = []
    original = __import__(
        "sql_agent.validator", fromlist=["validate_sql"]
    ).validate_sql

    def counting_validate(sql: str):
        validate_calls.append(sql)
        return original(sql)

    monkeypatch.setattr("sql_agent.workflow.validate_sql", counting_validate)

    workflow = build_sql_workflow(_mock_generator([_success_response()]))
    workflow.invoke({"question": "q", "attempts": 0})

    assert len(validate_calls) == 1


def test_execute_called_once_on_success_path(monkeypatch):
    execute_calls: list[str] = []

    def counting_execute(sql, max_rows=100):
        execute_calls.append(sql)
        from sql_agent.tools.execution import execute_validated_sql

        return execute_validated_sql(sql, max_rows=max_rows)

    monkeypatch.setattr(
        "sql_agent.workflow.execute_validated_sql",
        counting_execute,
    )

    workflow = build_sql_workflow(_mock_generator([_success_response()]))
    workflow.invoke({"question": "q", "attempts": 0})

    assert len(execute_calls) == 1


def test_max_generation_attempts_enforced():
    workflow = build_sql_workflow(
        _mock_generator(
            [
                _success_response(UNSAFE_SQL),
                _success_response(UNSAFE_SQL),
                _success_response(UNSAFE_SQL),
            ]
        )
    )
    state = workflow.invoke({"question": "q", "attempts": 0})

    assert state["attempts"] == 3
    assert state["final_response"].status == "error"


def test_clarification_skips_validation_execution(monkeypatch):
    validate_called = {"value": False}
    execute_called = {"value": False}

    def fake_validate(_sql):
        validate_called["value"] = True
        return {"valid": True}

    def fake_execute(*_args, **_kwargs):
        execute_called["value"] = True
        return {"status": "success"}

    monkeypatch.setattr("sql_agent.workflow.validate_sql", fake_validate)
    monkeypatch.setattr(
        "sql_agent.workflow.execute_validated_sql",
        fake_execute,
    )

    clarification = SQLResponse(
        query="q",
        status="clarification_required",
        sql=None,
        tables_used=[],
        error=None,
        clarification_question="Which gender column?",
    )
    workflow = build_sql_workflow(_mock_generator([clarification]))
    state = workflow.invoke({"question": "q", "attempts": 0})

    assert state["final_response"].status == "clarification_required"
    assert validate_called["value"] is False
    assert execute_called["value"] is False


def test_unsafe_sql_never_executes(monkeypatch):
    execute_called = {"value": False}

    monkeypatch.setattr(
        "sql_agent.workflow.execute_validated_sql",
        lambda *a, **k: execute_called.update(value=True),
    )

    workflow = build_sql_workflow(
        _mock_generator(
            [
                _success_response(UNSAFE_SQL),
                _success_response(UNSAFE_SQL),
                _success_response(UNSAFE_SQL),
            ]
        )
    )
    workflow.invoke({"question": "q", "attempts": 0})

    assert execute_called["value"] is False


def test_final_success_requires_verification_and_execution():
    workflow = build_sql_workflow(_mock_generator([_success_response()]))
    state = workflow.invoke({"question": "q", "attempts": 0})

    assert state["final_response"].status == "success"
    assert state["validation"]["valid"] is True
    assert state["execution"]["status"] == "success"


def test_generator_exception_returns_error():
    agent = MagicMock()
    agent.invoke.side_effect = RuntimeError("model unavailable")

    workflow = build_sql_workflow(agent)
    state = workflow.invoke({"question": "q", "attempts": 0})

    error = state["final_response"].error or ""
    assert state["final_response"].status == "error"
    # Only the exception type is shown; its message may quote data.
    assert "RuntimeError" in error
    assert "model unavailable" not in error


def test_routing_helpers():
    assert route_after_generate({"generation_response": {"status": "error"}}) == "finalize"
    assert (
        route_after_generate(
            {"generation_response": {"status": "clarification_required"}}
        )
        == "finalize"
    )
    assert route_after_generate(
        {"generation_response": {"status": "success"}, "sql": "SELECT 1"}
    ) == "verify"
    assert route_after_generate(
        {"generation_response": {"status": "success"}, "attempts": 1}
    ) == "generate"
    assert route_after_generate(
        {"generation_response": {"status": "success"}, "attempts": 3}
    ) == "finalize"

    assert route_after_verify({"validation": {"valid": True}, "attempts": 1}) == "execute"
    assert route_after_verify({"validation": {"valid": False}, "attempts": 1}) == "generate"
    assert route_after_verify({"validation": {"valid": False}, "attempts": 3}) == "finalize"

    assert route_after_execute({"execution": {"status": "success"}, "attempts": 1}) == "finalize"
    assert route_after_execute({"execution": {"status": "error"}, "attempts": 1}) == "generate"


def test_generate_clears_stale_pipeline_fields():
    cleared = _clear_pipeline_state()
    assert cleared["validation"] is None
    assert cleared["execution"] is None
