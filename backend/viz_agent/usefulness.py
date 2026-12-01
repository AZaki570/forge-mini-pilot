"""Charts that say nothing are left out: one bar, two points, 0 0 0, or one value repeated almost everywhere.

The table already shows those numbers better. The rules match the web app's (securequery/lib/chartUsefulness.ts), so the
server never proposes or sends a chart the page would hide, and no chart-model call is spent on data that cannot support
one. Plain code, no model.
"""
from __future__ import annotations

import math
import os

from sql_agent.state import Presentation, QueryData

def enabled() -> bool:
    """SECUREQUERY_VIZ_FILTER=on drops charts that say next to nothing. Off by default: every table answer is shown with
    four charts, even a small one, rather than only a table."""
    return os.getenv("SECUREQUERY_VIZ_FILTER", "off").strip().lower() in {"on", "1", "true", "yes"}


# Fewer plotted values than this is two or three numbers a table shows better.
MIN_POINTS = 3
# One value repeated in at least this share of the points (100, 0, 0) leaves almost nothing to compare.
MOSTLY_THE_SAME = 2 / 3


def _number(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _column(data: QueryData, key: str | None) -> list[float]:
    return [n for row in data.rows if (n := _number(row.get(key))) is not None] if key else []


def repeated_share(values: list[float]) -> float:
    """The share of the values taken by the most repeated one (1 means they are all the same)."""
    if not values:
        return 1.0
    counts: dict[float, int] = {}
    for value in values:
        key = round(value, 9)
        counts[key] = counts.get(key, 0) + 1
    return max(counts.values()) / len(values)


def has_chartable_numbers(data: QueryData) -> bool:
    """Whether any number column could carry a chart at all. When none can, the chart model is not asked."""
    if not enabled():
        return True
    if data.row_count < MIN_POINTS:
        return False
    for column in data.columns:
        if column.data_type != "number":
            continue
        values = _column(data, column.key)
        if len(values) >= MIN_POINTS and repeated_share(values) < MOSTLY_THE_SAME:
            return True
    return False


def chart_carries_information(data: QueryData, presentation: Presentation) -> bool:
    """False for a chart that would show next to nothing: too few points, mostly one repeated value, or a degenerate scatter. Always True when the filter is switched off (SECUREQUERY_VIZ_FILTER=off)."""
    if not enabled():
        return True
    kind = presentation.type
    if kind == "forest":
        return bool(_column(data, presentation.x_axis))
    if kind == "kaplan_meier":
        return len(_column(data, presentation.y_axis)) >= 2
    if kind == "scatter":
        pairs = [(_number(row.get(presentation.x_axis)), _number(row.get(presentation.y_axis))) for row in data.rows]
        pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
        return (len(pairs) >= MIN_POINTS and len({round(x, 9) for x, _ in pairs}) >= 2
                and len({round(y, 9) for _, y in pairs}) >= 2)
    values = _column(data, presentation.y_axis)
    if kind == "pie":
        values = [v for v in values if v > 0]  # a pie draws only the positive values
    return len(values) >= MIN_POINTS and repeated_share(values) < MOSTLY_THE_SAME
