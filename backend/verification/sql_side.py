"""Turns the SQL agent's FinalResult into a forge Attempt the referee can compare."""
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable, Literal

import sqlglot
from sqlglot import exp

from forge.contracts import AgentReply, Attempt, RunResult, Scalar, Table
from forge.sandbox import MAX_TABLE_ROWS
from sql_agent.state import FinalResult

# The SQL agent says patient_days; forge says days (patient-days).
_UNIT = {"patient_days": "days"}


def _cell(value: Any) -> Scalar | None:
    """Match what the pandas sandbox produces for the same value."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return f"{value.isoformat()}T00:00:00"  # pandas Timestamps print midnight
    return value


def sql_columns(sql: str, known: Iterable[str]) -> list[str]:
    """Dataset columns the SQL refers to. Aliases and table names are not dataset columns."""
    known = set(known)
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return []
    return sorted({column.name for column in tree.find_all(exp.Column) if column.name in known})


def _value_columns(final: FinalResult) -> list[str]:
    meta = final.metadata
    skip = set(meta.key_columns) | {meta.n_column} if meta else set()
    return [column.key for column in final.data.columns if column.key not in skip]


def shape_of(final: FinalResult) -> Literal["scalar", "table"]:
    """A single value only when there is no group label to check; a labelled row stays a table."""
    if final.data is None:
        return "scalar"
    has_keys = bool(final.metadata and final.metadata.key_columns)
    if not has_keys and len(final.data.rows) == 1 and len(_value_columns(final)) == 1:
        return "scalar"
    return "table"


def _failed(reply: AgentReply, error: str, columns: list[str]) -> Attempt:
    return Attempt(agent="writer", reply=reply, run=RunResult(ok=False, error=error), columns_in_code=columns)


_COUNT_UNITS = {"patients", "icu_stays", "days"}
_MEASURE_AGGREGATES = (exp.Avg, exp.Median, exp.Stddev, exp.StddevPop, exp.Variance, exp.VariancePop, exp.Quantile)


def _inferred_counted_by(final: FinalResult, sql: str) -> str | None:
    """When the SQL agent did not say what it counted: an average, median or other measure is a "value".
    Anything else (a count of what?) is left unsaid, because guessing it could hide a real disagreement."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb") if sql else None
    except sqlglot.errors.SqlglotError:
        tree = None
    if tree is not None:
        aggregates = list(tree.find_all(exp.AggFunc))
        if aggregates and not any(isinstance(node, exp.Count) for node in aggregates) and any(
            isinstance(node, _MEASURE_AGGREGATES) for node in aggregates
        ):
            return "value"
    return None


def _inferred_keys(final: FinalResult) -> list[str]:
    """Group labels are the text columns of a table the SQL agent did not declare keys for."""
    if final.data is None or len(final.data.rows) < 2:
        return []
    return [
        column.key for column in final.data.columns
        if all(row.get(column.key) is None or isinstance(row.get(column.key), str) for row in final.data.rows)
    ]


def _count_label_fixed(reply: AgentReply, final: FinalResult, rows: list[dict]) -> AgentReply:
    """A count is a whole number. When the SQL agent labelled the answer as a count but a value is fractional
    (an average, for example), the label is wrong: it is a measurement, so call it "value"."""
    if reply.unit not in _COUNT_UNITS:
        return reply
    skip = set(final.metadata.key_columns) | {final.metadata.n_column} if final.metadata else set()
    for row in rows:
        for name, value in row.items():
            if name in skip or isinstance(value, bool) or not isinstance(value, float):
                continue
            if not value.is_integer():
                return reply.model_copy(update={"unit": "value", "denominator": None})
    return reply


def _declared_columns(meta, output_columns: list[str]) -> tuple[list[str], str | None]:
    """The key and count columns the SQL agent declared, matched to the columns the query really returned.

    A small model often names the count column loosely ("count" for `patient_count`). Pointing at the one count-like
    column that exists fixes that bookkeeping slip; the answer itself is still compared as it was returned.
    """
    if not meta:
        return [], None
    have = {name.lower(): name for name in output_columns}
    keys = [have[k.lower()] for k in meta.key_columns if k.lower() in have]
    n_column = None
    if meta.n_column:
        wanted = meta.n_column.lower()
        if wanted in have:
            n_column = have[wanted]
        else:
            close = [name for low, name in have.items() if name not in keys and (wanted in low or low in wanted)]
            if len(close) == 1:
                n_column = close[0]
    return keys if len(keys) == len(meta.key_columns) else list(meta.key_columns), n_column


def final_to_attempt(final: FinalResult, known_columns: Iterable[str]) -> Attempt:
    """Convert the SQL agent's FinalResult into a forge Attempt for the referee. The run fails (with a reason) when there is no answer, no `counted_by`, the result was truncated, or it has more than MAX_TABLE_ROWS rows. An empty table is a real answer."""
    meta = final.metadata
    sql = (meta.sql if meta else None) or ""
    columns = sql_columns(sql, known_columns) if sql else []
    counted_by = (meta.counted_by if meta else None) or _inferred_counted_by(final, sql)
    output_columns = [column.key for column in final.data.columns] if final.data else []
    declared_keys, declared_n = _declared_columns(meta, output_columns)
    reply = AgentReply(
        code=sql,
        unit=_UNIT.get(counted_by, counted_by) if counted_by else "value",
        denominator=_UNIT.get(meta.denominator, meta.denominator) if meta and meta.denominator else None,
        key_columns=declared_keys,
        n_column=declared_n,
        assumptions=list(meta.assumptions) if meta else [],
    )
    if final.status != "success" or final.data is None:
        return _failed(reply, "SQL agent did not return an answer", columns)
    if not counted_by:
        return _failed(reply, "SQL agent did not say what it counted", columns)
    if final.data.truncated or len(final.data.rows) > MAX_TABLE_ROWS:
        return _failed(reply, f"answer table has more than {MAX_TABLE_ROWS} rows, too large to check", columns)
    # No rows is a real answer ("no group meets the conditions"), compared like any other table, not a failure.

    rows = [{name: _cell(value) for name, value in row.items()} for row in final.data.rows]
    reply = _count_label_fixed(reply, final, rows)
    if not reply.key_columns:
        reply = reply.model_copy(update={"key_columns": _inferred_keys(final)})
    if any(not isinstance(value, (bool, int, float, str, type(None))) for row in rows for value in row.values()):
        return _failed(reply, "answer has a value type that can't be checked", columns)
    if shape_of(final) == "scalar":
        answer = rows[0][_value_columns(final)[0]]
    else:
        answer = Table(columns=[column.key for column in final.data.columns], rows=rows)
    return Attempt(agent="writer", reply=reply, run=RunResult(ok=True, answer=answer), columns_in_code=columns)
