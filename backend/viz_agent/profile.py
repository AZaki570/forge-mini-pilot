"""A data-free description of a SQL result for the visualization agent.

The model sees column names, types, cardinalities and numeric ranges, never the rows
themselves, so the privacy promise made to users ("the model sees your question and the
schema, not patient rows") also holds for the visualization step.
"""
from __future__ import annotations

import re
from typing import Any

from sql_agent.state import QueryData

_ISO_DATE = re.compile(r"^\d{4}-\d{2}(-\d{2})?([T ]|$)")
_TIME_NAME = re.compile(r"(^|_)(date|day|week|month|quarter|year|hour|time|period)s?($|_)", re.I)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _monotonic(values: list[Any]) -> str | None:
    if len(values) < 3:
        return None
    pairs = list(zip(values, values[1:]))
    try:
        if all(a <= b for a, b in pairs):
            return "ascending"
        if all(a >= b for a, b in pairs):
            return "descending"
    except TypeError:
        return None
    return None


def build_profile(data: QueryData) -> dict[str, Any]:
    columns: list[dict[str, Any]] = []
    for column in data.columns:
        values = [row.get(column.key) for row in data.rows]
        present = [v for v in values if v is not None]
        entry: dict[str, Any] = {
            "key": column.key,
            "label": column.label,
            "data_type": column.data_type,
            "distinct": len({repr(v) for v in present}),
            "nulls": len(values) - len(present),
        }
        numeric = [v for v in present if _is_number(v)]
        if present and len(numeric) == len(present):
            entry["min"] = min(numeric)
            entry["max"] = max(numeric)
            entry["integer_valued"] = all(float(v).is_integer() for v in numeric)
        strings = [v for v in present if isinstance(v, str)]
        if strings and len(strings) == len(present):
            entry["max_label_length"] = max(len(v) for v in strings)
            if all(_ISO_DATE.match(v) for v in strings):
                entry["looks_like_date"] = True
        if _TIME_NAME.search(column.key):
            entry["time_like_name"] = True
        order = _monotonic(present)
        if order:
            entry["row_order"] = order
        columns.append(entry)
    return {
        "row_count": data.row_count,
        "truncated": data.truncated,
        "columns": columns,
    }


def is_simple_shape(data: QueryData) -> bool:
    """A result a rule can chart without asking the model: a handful of labelled values (a label or time column and
    one number column), or a time-like first column with a number. The model adds little there."""
    if len(data.columns) != 2 or data.truncated or not 2 <= data.row_count <= 40:
        return False
    first, second = data.columns
    values = [row.get(second.key) for row in data.rows]
    present = [v for v in values if v is not None]
    if not present or not all(_is_number(v) for v in present):
        return False
    labels = [row.get(first.key) for row in data.rows]
    return not all(_is_number(v) for v in labels if v is not None) or bool(_TIME_NAME.search(first.key))
