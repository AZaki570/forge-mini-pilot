"""
Deterministic SQL verification (syntax, safety, schema).

The LangGraph ``verify`` node and ``validator.validate_sql`` enforce read-only
SQL with structural and denylisted-function checks against the configured
dataset. This module exposes the same
checks for tests and direct API use outside the workflow.
"""

from __future__ import annotations

from .tools.execution import run_sql
from .validator import validate_sql


def verify_sql(sql: str) -> dict:
    """Run syntax, safety, and schema-reference validation."""

    return validate_sql(sql)


def verify_and_execute_sql(sql: str, *, max_rows: int = 100) -> dict:
    """
    Verify SQL, then execute when validation passes.

    Execution re-runs verification inside ``run_sql`` (fail-closed).
    """

    validation = verify_sql(sql)
    if not validation["valid"]:
        return {
            "status": "error",
            "error": validation["error"],
            "validation_stage": validation["stage"],
        }

    execution = run_sql(sql, max_rows=max_rows)
    if execution["status"] != "success":
        return {
            "status": "error",
            "error": execution["error"],
            "execution_stage": execution.get("stage"),
        }

    return {
        "status": "success",
        "error": None,
        "verified": True,
        "validation": validation,
        "execution": execution,
    }


# Backward-compatible alias
verify_validated_sql = verify_and_execute_sql
