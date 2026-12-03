"""Validate and run agent-generated DuckDB queries over the prepared frame."""
from __future__ import annotations

from decimal import Decimal
import math
import threading
from datetime import date, datetime, time

import duckdb
import pandas as pd
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify

from forge.contracts import RunResult
try:
    from core.dataset_roles import identifier_columns
except ImportError:  # pragma: no cover - run without backend/ on the path
    from backend.core.dataset_roles import identifier_columns

TABLE_NAME = "icu_patient_days"
MAX_SQL_LENGTH = 20_000
MAX_RESULT_ROWS = 500
MAX_RESULT_COLUMNS = 3
MAX_RESULT_TEXT = 200
BLOCKED_FUNCTIONS = {
    "getenv", "read_csv", "read_csv_auto", "read_parquet", "parquet_scan", "read_json",
    "read_json_auto", "read_ndjson", "read_text", "read_blob", "read_xlsx", "glob",
    "sqlite_scan", "postgres_scan", "mysql_scan", "query", "query_table", "query_table_path",
}


class UnsafeSQL(ValueError):
    """Raised when a generated statement exceeds the SQL execution policy."""


def _function_name(function: exp.Func) -> str:
    if isinstance(function, exp.Anonymous):
        return function.name.casefold()
    return function.sql_name().casefold()


def _root_selects(query: exp.Expr) -> list[exp.Select]:
    if isinstance(query, exp.Select):
        return [query]
    if isinstance(query, (exp.Union, exp.Intersect, exp.Except)):
        return _root_selects(query.this) + _root_selects(query.expression)
    return []


def validate_sql(
    sql: str, columns: list[str] | pd.Index, visualization: bool = False, identifiers: set[str] | None = None,
) -> tuple[exp.Expr, list[str]]:
    """Parse one read-only query, constrain its data sources, and return used columns.

    `identifiers` are the columns the data dictionary describes as identifying a patient, stay or admission (they may be
    counted but never returned); a runner computes them with dataset_roles.identifier_columns."""
    if identifiers is None:  # no dictionary at hand: the roles module reads the column names, its documented last resort
        identifiers = identifier_columns(pd.DataFrame(columns=[str(c) for c in columns]), None)
    id_columns = {str(name).casefold() for name in identifiers}
    if not isinstance(sql, str) or not sql.strip():
        raise UnsafeSQL("query is empty")
    if len(sql) > MAX_SQL_LENGTH:
        raise UnsafeSQL("query is too long")

    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except Exception as exc:
        raise UnsafeSQL("query could not be parsed") from exc
    if len(statements) != 1 or statements[0] is None:
        raise UnsafeSQL("exactly one SQL statement is allowed")
    query = statements[0]
    if not isinstance(query, exp.Query):
        raise UnsafeSQL("only SELECT queries are allowed")
    if query.args.get("into") or query.args.get("locks"):
        raise UnsafeSQL("queries with output targets or locks are not allowed")

    available = {str(name).casefold(): str(name) for name in columns}
    cte_names = {
        cte.args["alias"].name.casefold()
        for cte in query.find_all(exp.CTE)
        if cte.args.get("alias") is not None
    }
    if TABLE_NAME in cte_names:
        raise UnsafeSQL("the dataset table name cannot be shadowed")
    reads_dataset = False
    for table in query.find_all(exp.Table):
        if table.catalog or table.db:
            raise UnsafeSQL("qualified or external tables are not allowed")
        if not isinstance(table.this, exp.Identifier):
            raise UnsafeSQL("table functions are not allowed")
        table_name = table.name.casefold()
        if table_name == TABLE_NAME:
            reads_dataset = True
        elif table_name not in cte_names:
            raise UnsafeSQL("query uses an unknown table")
    if not reads_dataset:
        raise UnsafeSQL(f"query must read from {TABLE_NAME}")

    for function in query.find_all(exp.Func):
        if _function_name(function) in BLOCKED_FUNCTIONS:
            raise UnsafeSQL("file, network, and environment functions are not allowed")

    # COUNT(*) is a safe scalar aggregate. A projected wildcard could reveal patient rows.
    for star in query.find_all(exp.Star):
        if not isinstance(star.parent, exp.Count):
            raise UnsafeSQL("wildcard projections are not allowed")

    # IDs may be used to deduplicate or count patients, but must not be returned as an answer.
    for select in _root_selects(query):
        for projection in select.expressions:
            id_columns = {
                column.name.casefold() for column in projection.find_all(exp.Column)
            } & id_columns
            if id_columns and not any(isinstance(node, exp.Count) for node in projection.walk()):
                raise UnsafeSQL("patient identifiers may only be used in counts")

    if visualization:
        if not isinstance(query, exp.Select):
            raise UnsafeSQL("visualization queries must return one grouped result set")
        if not any(isinstance(node, exp.AggFunc) for node in query.expressions for node in node.walk()):
            raise UnsafeSQL("visualization queries must return aggregated values")
        for column in query.find_all(exp.Column):
            if column.name.casefold() in id_columns:
                parent = column.parent
                while parent is not None and not isinstance(parent, exp.Count):
                    parent = parent.parent
                if parent is None:
                    raise UnsafeSQL("patient identifiers may only be used in counts")
        group = query.args.get("group")
        if not group:
            raise UnsafeSQL("visualization queries must group values for the chart")

    try:
        qualify(
            query.copy(),
            dialect="duckdb",
            schema={TABLE_NAME: {name: "VARCHAR" for name in available}},
            identify=False,
            quote_identifiers=False,
            validate_qualify_columns=True,
        )
    except Exception as exc:
        raise UnsafeSQL("query references an unknown table or column") from exc

    used = sorted({
        available[column.name.casefold()]
        for column in query.find_all(exp.Column)
        if column.name.casefold() in available
    })
    return query, used


def _scalar(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, (bool, int, float, str)):
        return value
    return None


class SQLRunner:
    """Run generated SQL in a fresh in-memory DuckDB with external access disabled."""

    def __init__(self, df: pd.DataFrame, dictionary=None):
        self.df = df
        # identifiers as the dictionary describes them (names alone only when the dataset has no dictionary at all)
        self.identifiers = {str(name) for name in identifier_columns(df, dictionary)}

    def run(self, sql: str, timeout: float = 20.0, visualization: bool = False) -> tuple[RunResult, list[str]]:
        try:
            _, used = validate_sql(sql, self.df.columns, visualization=visualization, identifiers=self.identifiers)
        except UnsafeSQL as exc:
            return RunResult(ok=False, error=f"Unsafe SQL: {exc}"), []

        try:
            connection = duckdb.connect(
                ":memory:",
                config={"enable_external_access": "false", "threads": "1"},
            )
        except Exception as exc:
            return RunResult(ok=False, error=f"SQL setup failed: {type(exc).__name__}"), []

        timed_out = threading.Event()

        def interrupt_query() -> None:
            timed_out.set()
            try:
                connection.interrupt()
            except Exception:
                pass

        timer = threading.Timer(timeout, interrupt_query)
        timer.daemon = True
        try:
            connection.register(TABLE_NAME, self.df)
            timer.start()
            cursor = connection.execute(sql)
            if visualization:
                names = [str(item[0]) for item in cursor.description or []]
                if len(names) not in (2, 3) or len(names) > MAX_RESULT_COLUMNS:
                    return RunResult(ok=False, error="Chart data must have x, y, and optional color columns"), []
                if len(set(names)) != len(names) or not {"x", "y"}.issubset(names):
                    return RunResult(ok=False, error="Chart data must use unique x and y column names"), []
                if len(names) == 3 and set(names) != {"x", "y", "color"}:
                    return RunResult(ok=False, error="Chart data has an unexpected column"), []
                if any(name.casefold() in {item.casefold() for item in self.identifiers} for name in names):
                    return RunResult(ok=False, error="Patient identifiers cannot be chart data"), []
                rows = cursor.fetchmany(MAX_RESULT_ROWS + 1)
                if len(rows) > MAX_RESULT_ROWS:
                    return RunResult(ok=False, error=f"Chart data exceeds {MAX_RESULT_ROWS} rows"), []
                try:
                    data = [
                        {name: self._data_cell(value) for name, value in zip(names, row)}
                        for row in rows
                    ]
                except ValueError as exc:
                    return RunResult(ok=False, error=f"Chart data contains an unsupported value: {exc}"), []
                return RunResult(ok=True, data=data, data_columns=names), used
            if not cursor.description or len(cursor.description) != 1:
                return RunResult(ok=False, error="SQL answer must contain one column"), []
            rows = cursor.fetchmany(2)
            if len(rows) != 1:
                return RunResult(ok=False, error="SQL answer must contain exactly one row"), []
            answer = _scalar(rows[0][0])
            if answer is None or (isinstance(answer, float) and not pd.notna(answer)):
                return RunResult(ok=False, error="SQL answer is missing or not a scalar"), []
            return RunResult(ok=True, answer=answer, column_summary=self._column_summary(used)), used
        except Exception as exc:
            if timed_out.is_set():
                return RunResult(ok=False, error=f"SQL query timed out after {timeout:g} seconds"), []
            return RunResult(ok=False, error=f"SQL execution failed: {type(exc).__name__}"), []
        finally:
            timer.cancel()
            connection.close()

    def _column_summary(self, used: list[str]) -> dict[str, list[float]]:
        summary = {}
        for name in used:
            values = self.df[name]
            if pd.api.types.is_numeric_dtype(values) and values.notna().any():
                summary[name] = [float(values.min()), float(values.max())]
        return summary

    @staticmethod
    def _data_cell(value):
        if hasattr(value, "item"):
            value = value.item()
        if value is None:
            return None
        if isinstance(value, Decimal):
            if value.is_nan():
                return None
            value = int(value) if value == value.to_integral_value() else float(value)
        if isinstance(value, float) and math.isnan(value):
            return None
        if isinstance(value, (datetime, date, time)):
            return value.isoformat()
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("non-finite number")
            return value
        if isinstance(value, str) and len(value) <= MAX_RESULT_TEXT:
            return value
        raise ValueError("only short text, dates, and finite numbers are allowed")
