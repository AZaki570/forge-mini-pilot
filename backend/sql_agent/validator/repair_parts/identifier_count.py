"""Counting an identifier column always counts distinct values: each row of the table is one ICU day."""
from __future__ import annotations

import sqlglot
from sqlglot import exp

from .helpers import _is_id


def fix_distinct_identifier_count(sql: str) -> str:
    """`COUNT(patient_id)` becomes `COUNT(DISTINCT patient_id)` for every identifier column the dictionary names.

    One row is one ICU day, so counting an identifier without DISTINCT counts days, never patients or stays. A window
    COUNT is left alone (DuckDB has no DISTINCT there). Anything that does not parse is returned unchanged."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return sql
    changed = False
    for count in tree.find_all(exp.Count):
        target = count.this
        if isinstance(target, exp.Column) and _is_id(target.name) and count.find_ancestor(exp.Window) is None:
            count.set("this", exp.Distinct(expressions=[target.copy()]))
            changed = True
    return tree.sql(dialect="duckdb") if changed else sql
