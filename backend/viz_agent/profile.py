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
_TIME_TYPES = {"date", "datetime"}


def dictionary_time_columns(frame: Any, dictionary: Any) -> frozenset[str]:
    """The columns the dataset's DICTIONARY says are a time axis: a declared date / datetime type, or the day index it
    describes. The name of a column never decides. The caller passes the dataset's own frame and dictionary."""
    try:
        from core.dataset_roles import column_type, day_column
    except ImportError:  # pragma: no cover
        from backend.core.dataset_roles import column_type, day_column
    found = {str(name) for name in frame.columns if column_type(str(name), frame, dictionary)[0] in _TIME_TYPES}
    day = day_column(frame, dictionary)
    if day:
        found.add(str(day))
    return frozenset(found)


def _time_like(column: Any, strings: list[Any], time_columns: frozenset[str]) -> bool:
    """A result column is a time axis when the dictionary says so (`time_columns`), when the result itself types it as a
    date, or when every value is an ISO date. A computed column's name says nothing."""
    if column.key in time_columns or getattr(column, "data_type", None) in _TIME_TYPES:
        return True
    return bool(strings) and all(isinstance(v, str) and _ISO_DATE.match(v) for v in strings)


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


def build_profile(data: QueryData, time_columns: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Describe each result column (type, distinct count, nulls, numeric min/max, label length) for the chart model. No data values are included. `time_columns` are the keys the dictionary says are time axes."""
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
        if _time_like(column, present, time_columns):
            entry["time_like"] = True
        order = _monotonic(present)
        if order:
            entry["row_order"] = order
        columns.append(entry)
    return {
        "row_count": data.row_count,
        "truncated": data.truncated,
        "columns": columns,
    }


def is_simple_shape(data: QueryData, time_columns: frozenset[str] = frozenset()) -> bool:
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
    return not all(_is_number(v) for v in labels if v is not None) or _time_like(first, [v for v in labels if v is not None], time_columns)


def is_small_summary(data: QueryData) -> bool:
    """A few groups with many measures each (4 rows by 5 measures): a summary table. The table shows every number exactly,
    and a rule-based chart is still drawn when one carries information, so the chart-model call is not worth its
    ~2,000 input tokens. SECUREQUERY_VIZ_MODEL=always still asks the model."""
    if data.truncated or not 1 <= data.row_count <= 4:
        return False
    return sum(1 for column in data.columns if column.data_type == "number") >= 3
