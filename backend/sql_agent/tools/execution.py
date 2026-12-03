"""Runs SQL against the mounted dataset in an in-memory DuckDB: row cap, JSON-safe values, schema-error hints, and the
validated-run entry points.
"""
import math
import threading
import time as _time
from datetime import date, datetime, time
from decimal import Decimal

import duckdb
import pandas as pd
from langchain_core.tools import tool

from ..validator import validate_sql
from .database import read_data, read_patient_summary, use_dataset, SUMMARY_TABLE, TABLE_NAME


MAX_RESULT_ROWS = 1000
DEFAULT_MAX_ROWS = 100


def _serialize_value(value):
    """Convert query results into JSON-compatible values."""

    if value is None:
        return None

    if isinstance(value, Decimal):
        return float(value) if value.is_finite() else None

    if isinstance(value, (datetime, date, time)):
        return value.isoformat()

    if isinstance(value, float):
        return value if math.isfinite(value) else None

    if isinstance(value, dict):
        return {
            str(key): _serialize_value(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [_serialize_value(item) for item in value]

    if isinstance(value, pd.Timedelta):
        return str(value)

    if hasattr(value, "item"):
        return _serialize_value(value.item())

    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass

    return value


def _check_max_rows(max_rows: int) -> dict | None:
    if (
        not isinstance(max_rows, int)
        or isinstance(max_rows, bool)
        or not 1 <= max_rows <= MAX_RESULT_ROWS
    ):
        return {
            "status": "error",
            "stage": "execution",
            "error": f"max_rows must be between 1 and {MAX_RESULT_ROWS}.",
        }
    return None


SANDBOX_TIMEOUT_SECONDS = 20.0


_SCHEMA_ERRORS = (duckdb.BinderException, duckdb.CatalogException, duckdb.ParserException)


def _schema_error_detail(exc: Exception) -> str | None:
    """DuckDB's own explanation, for the retry message only, and only for errors about names and structure.

    Binder, catalog and parser errors talk about columns, functions and syntax taken from the SQL and the schema.
    They never quote a stored value (conversion and constraint errors can, so those stay masked). The text is cut
    to its first lines and the echoed SQL excerpt is dropped.
    """
    if not isinstance(exc, _SCHEMA_ERRORS):
        return None
    lines = []
    for line in str(exc).splitlines():
        line = line.strip()
        if not line or line.startswith("LINE ") or set(line) <= {"^", " "}:
            continue
        lines.append(line)
        if len(lines) == 3:
            break
    detail = " ".join(lines)[:400]
    from ..validator.binder import duckdb_hint

    hint = duckdb_hint(str(exc))
    return (f"{detail} Fix: {hint}" if hint else detail) or None


def _execute_query(
    sql: str,
    max_rows: int,
    *,
    expose_errors: bool = False,
    timeout: float | None = None,
) -> dict:
    """Run validated SQL against the in-memory DuckDB dataset.

    ``expose_errors`` returns DuckDB's own message (for a human editing SQL);
    the agent path keeps it masked so row values never reach a model.
    """

    timer: threading.Timer | None = None
    try:
        data = read_data()

        with duckdb.connect(
            ":memory:",
            config={
                "enable_external_access": "false",
                "allow_unsigned_extensions": "false",
                "threads": "2",
                "memory_limit": "512MB",
            },
        ) as conn:
            conn.register(TABLE_NAME, data)
            if SUMMARY_TABLE in sql.lower():  # built (once per dataset) only when a query reads it
                summary = read_patient_summary()
                if summary is not None:
                    conn.register(SUMMARY_TABLE, summary.frame)
            if timeout:
                timer = threading.Timer(timeout, conn.interrupt)
                timer.daemon = True
                timer.start()
            cursor = conn.execute(sql)
            if timer is not None:
                timer.cancel()

            columns = [
                description[0]
                for description in cursor.description
            ]

            raw_rows = cursor.fetchmany(max_rows + 1)
            truncated = len(raw_rows) > max_rows
            raw_rows = raw_rows[:max_rows]

            rows = [
                {
                    column: _serialize_value(value)
                    for column, value in zip(columns, row)
                }
                for row in raw_rows
            ]

        return {
            "status": "success",
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "error": None,
        }

    except Exception as exc:
        if expose_errors:
            message = str(exc).strip() or type(exc).__name__
            if isinstance(exc, duckdb.InterruptException):
                message = f"Query stopped after {timeout:g}s."
            return {"status": "error", "stage": "execution", "error": message}
        failure = {
            "status": "error",
            "stage": "execution",
            # Database exception text can quote a value from an uploaded row.
            # Keep retry feedback useful without sending that value to the model.
            "error": f"Query execution failed ({type(exc).__name__}).",
        }
        detail = _schema_error_detail(exc)
        if detail:
            failure["detail"] = detail
        return failure
    finally:
        if timer is not None:
            timer.cancel()


def run_sql(sql: str, max_rows: int = DEFAULT_MAX_ROWS) -> dict:
    """
    Validate and execute read-only SQL.

    Always runs deterministic validation before execution so callers
    cannot bypass safety checks.
    """

    limit_error = _check_max_rows(max_rows)
    if limit_error:
        return limit_error

    validation = validate_sql(sql)
    if not validation["valid"]:
        return {
            "status": "error",
            "stage": validation.get("stage", "validation"),
            "error": validation.get("error", "SQL validation failed."),
        }

    sql = validation.get("sql") or sql  # the validator may have repaired a dropped column
    outcome = _execute_query(sql, max_rows)
    if validation.get("repaired") and isinstance(outcome, dict):
        outcome["sql"] = sql
    return outcome


def run_sandbox_sql(
    frame: pd.DataFrame,
    dictionary: pd.DataFrame,
    sql: str,
    max_rows: int = MAX_RESULT_ROWS,
) -> dict:
    """Run user-written SQL against one mounted dataset.

    Same safety validation as the agent (plus set operations), real error
    messages, and a wall-clock timeout. Never called from a model path.
    """

    limit_error = _check_max_rows(max_rows)
    if limit_error:
        return limit_error

    started = _time.perf_counter()
    with use_dataset(frame, dictionary):
        validation = validate_sql(sql, allow_set_operations=True, allow_identifiers=True)  # the user's own SQL
        if not validation["valid"]:
            return {
                "status": "error",
                "stage": validation.get("stage", "validation"),
                "error": validation.get("error", "SQL validation failed."),
            }
        ran = validation.get("sql") or sql  # run what was validated, repairs included
        result = _execute_query(
            ran,
            max_rows,
            expose_errors=True,
            timeout=SANDBOX_TIMEOUT_SECONDS,
        )
    result["elapsed_ms"] = round((_time.perf_counter() - started) * 1000)
    if ran != sql:
        result["sql"] = ran
    return result


def execute_validated_sql(sql: str, max_rows: int = DEFAULT_MAX_ROWS) -> dict:
    """
    Execute SQL after the workflow validation node has passed.

    Re-validates before execution to preserve independent safety enforcement.
    """

    return run_sql(sql, max_rows=max_rows)


@tool
def execute_sql(sql: str, max_rows: int = DEFAULT_MAX_ROWS) -> dict:
    """
    Validate and execute a read-only DuckDB SQL query.

    SQL is automatically validated before execution.
    """

    return run_sql(sql, max_rows=max_rows)
