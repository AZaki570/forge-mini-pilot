"""Deterministic chart validation for the visualization agent.

The visualization agent proposes chart specs from a data-free profile of the SQL
result. Everything here checks those proposals against the real rows on the server,
so an invalid or hallucinated spec degrades to a table instead of a broken chart.
"""
from __future__ import annotations

import math
import re
from typing import Any

from sql_agent.state import Presentation, QueryData

CHART_PRESENTATION_TYPES = frozenset(
    {
        "bar",
        "line",
        "pie",
        "scatter",
        "area",
        "stacked_bar",
        "horizontal_bar",
        "heatmap",
        "sankey",
        "histogram",
        "kaplan_meier",
        "forest",
    }
)


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _special_presentation_from_spec(
    *,
    data: QueryData,
    default_title: str,
    candidate: dict[str, Any],
    chart_type: str,
) -> Presentation | None:
    keys = {column.key for column in data.columns}
    numeric_keys = {column.key for column in data.columns if column.data_type == "number"}
    x_axis = candidate.get("x_axis")
    y_axis = candidate.get("y_axis")
    color_series = candidate.get("color_series")
    lower_bound = candidate.get("lower_bound")
    upper_bound = candidate.get("upper_bound")

    if x_axis not in keys or y_axis not in keys or x_axis == y_axis:
        return None
    if color_series is not None and (
        color_series not in keys
        or color_series in {x_axis, y_axis, lower_bound, upper_bound}
    ):
        return None

    has_bounds = lower_bound is not None or upper_bound is not None
    if has_bounds and (
        lower_bound not in numeric_keys
        or upper_bound not in numeric_keys
        or lower_bound == upper_bound
        or lower_bound in {x_axis, y_axis, color_series}
        or upper_bound in {x_axis, y_axis, color_series}
    ):
        return None

    title = candidate.get("title") or default_title
    description = candidate.get("description")
    x_label = candidate.get("x_label")
    y_label = candidate.get("y_label")
    color_label = candidate.get("color_label")

    if chart_type == "forest":
        reference_value = _finite_number(candidate.get("reference_value"))
        log_scale = candidate.get("log_scale") is True
        if (
            x_axis not in numeric_keys
            or lower_bound not in numeric_keys
            or upper_bound not in numeric_keys
            or reference_value is None
            or len(data.rows) < 2
        ):
            return None

        labels: set[str] = set()
        pairs: set[tuple[str, str | None]] = set()
        groups: set[str] = set()
        for row in data.rows:
            estimate = _finite_number(row.get(x_axis))
            low = _finite_number(row.get(lower_bound))
            high = _finite_number(row.get(upper_bound))
            label = row.get(y_axis)
            group = row.get(color_series) if color_series else None
            if (
                estimate is None
                or low is None
                or high is None
                or label is None
                or low > estimate
                or estimate > high
                or (log_scale and min(estimate, low, high, reference_value) <= 0)
                or (color_series is not None and group is None)
            ):
                return None
            labels.add(repr(label))
            group_value = repr(group) if group is not None else None
            if group_value is not None:
                groups.add(group_value)
            pairs.add((repr(label), group_value))
        if len(labels) < 2 or len(groups) > 6 or len(pairs) != len(data.rows):
            return None

        return Presentation(
            type="forest",
            x_axis=x_axis,
            y_axis=y_axis,
            color_series=color_series,
            lower_bound=lower_bound,
            upper_bound=upper_bound,
            reference_value=reference_value,
            log_scale=log_scale,
            x_label=x_label,
            y_label=y_label,
            color_label=color_label,
            title=title,
            description=description,
        )

    if chart_type == "kaplan_meier":
        if x_axis not in numeric_keys or y_axis not in numeric_keys or x_axis in {lower_bound, upper_bound}:
            return None

        grouped: dict[str, list[tuple[float, float, float | None, float | None]]] = {}
        pairs: set[tuple[str, str | None]] = set()
        groups: set[str] = set()
        for row in data.rows:
            time_value = _finite_number(row.get(x_axis))
            survival = _finite_number(row.get(y_axis))
            low = _finite_number(row.get(lower_bound)) if has_bounds else None
            high = _finite_number(row.get(upper_bound)) if has_bounds else None
            group = row.get(color_series) if color_series else None
            if (
                time_value is None
                or survival is None
                or time_value < 0
                or not 0 <= survival <= 1
                or (has_bounds and (low is None or high is None))
                or (has_bounds and (low > survival or survival > high))
                or (has_bounds and (low < 0 or high > 1))
                or (color_series is not None and group is None)
            ):
                return None
            group_value = repr(group) if group is not None else ""
            if group is not None:
                groups.add(group_value)
            pair = (repr(time_value), group_value if color_series else None)
            if pair in pairs:
                return None
            pairs.add(pair)
            grouped.setdefault(group_value, []).append((time_value, survival, low, high))

        if len(groups) > 6:
            return None
        for points in grouped.values():
            points.sort(key=lambda point: point[0])
            if (
                len(points) < 2
                or not math.isclose(points[0][0], 0.0, abs_tol=1e-9)
                or not math.isclose(points[0][1], 1.0, abs_tol=1e-9)
                or any(
                    current[1] > previous[1]
                    for previous, current in zip(points, points[1:])
                )
            ):
                return None
            if has_bounds and (
                points[0][2] is None
                or points[0][3] is None
                or not math.isclose(points[0][2], 1.0, abs_tol=1e-9)
                or not math.isclose(points[0][3], 1.0, abs_tol=1e-9)
            ):
                return None

        return Presentation(
            type="kaplan_meier",
            x_axis=x_axis,
            y_axis=y_axis,
            color_series=color_series,
            lower_bound=lower_bound,
            upper_bound=upper_bound,
            x_label=x_label,
            y_label=y_label,
            color_label=color_label,
            title=title,
            description=description,
        )

    return None


def _presentation_from_spec(
    *,
    data: QueryData,
    default_title: str,
    candidate: dict[str, Any],
) -> Presentation | None:
    """Build one chart presentation from model output + column keys."""
    chart_type = candidate.get("type")
    if chart_type in {"forest", "kaplan_meier"}:
        return _special_presentation_from_spec(
            data=data,
            default_title=default_title,
            candidate=candidate,
            chart_type=chart_type,
        )

    keys = {column.key for column in data.columns}
    numeric_keys = {column.key for column in data.columns if column.data_type == "number"}
    data_types = {column.key: column.data_type for column in data.columns}
    x_axis = candidate.get("x_axis")
    y_axis = candidate.get("y_axis")
    color_series = candidate.get("color_series")
    if x_axis not in keys:
        x_axis = next((column.key for column in data.columns if column.key not in numeric_keys), None)
    if y_axis not in numeric_keys:
        y_axis = next(
            (column.key for column in data.columns if column.key != x_axis and column.key in numeric_keys),
            None,
        )
    if x_axis is None and len(data.columns) > 1:
        x_axis = next((column.key for column in data.columns if column.key != y_axis), None)
    if chart_type not in CHART_PRESENTATION_TYPES:
        chart_type = "bar"
    if color_series not in keys or color_series in {x_axis, y_axis}:
        color_series = (
            next(
                (
                    column.key
                    for column in data.columns
                    if column.key not in {x_axis, y_axis}
                    and column.data_type != "number"
                ),
                None,
            )
            if len(data.columns) == 3
            else None
        )
    if chart_type in {"stacked_bar", "heatmap", "sankey"} and data_types.get(color_series) == "number":
        color_series = None
    if chart_type == "pie" and color_series:
        chart_type = "bar"
    if chart_type in {"stacked_bar", "heatmap", "sankey"}:
        if not color_series:
            chart_type = "bar"
        else:
            x_values = {repr(row.get(x_axis)) for row in data.rows}
            series_values = {repr(row.get(color_series)) for row in data.rows}
            has_multiple_x_values = len(x_values) > 1
            has_multiple_series_values = len(series_values) > 1
            has_grouped_x_values = len(x_values) < len(data.rows)
            if chart_type == "heatmap" and (
                not has_multiple_x_values
                or not has_multiple_series_values
                or len(x_values) > 24
                or len(series_values) > 8
            ):
                chart_type = "table"
            elif chart_type == "sankey" and (
                not has_multiple_x_values
                or not has_multiple_series_values
                or len(x_values) + len(series_values) > 40
                # a sankey cannot draw a negative or empty flow
                or any((_finite_number(row.get(y_axis)) or 0) <= 0 for row in data.rows)
            ):
                chart_type = "table"
            elif chart_type == "stacked_bar" and not (
                has_multiple_x_values
                and has_multiple_series_values
                and has_grouped_x_values
            ):
                chart_type = "bar"
    if chart_type == "histogram" and (
        color_series
        or len(data.rows) < 5
        or any((_finite_number(row.get(y_axis)) or 0) < 0 for row in data.rows)
    ):
        # a distribution needs five or more bins with counts and no split
        chart_type = "bar"
    chart_dimensions = [x_axis]
    if color_series and chart_type != "scatter":
        chart_dimensions.append(color_series)
    if chart_type != "scatter" and x_axis and y_axis:
        category_keys = [
            tuple(repr(row.get(key)) for key in chart_dimensions)
            for row in data.rows
        ]
        if len(category_keys) != len(set(category_keys)):
            chart_type = "table"
    if not x_axis or not y_axis:
        return None
    title = (candidate.get("title") if isinstance(candidate, dict) else None) or default_title
    if chart_type == "table":
        return Presentation(
            type="table",
            x_axis=x_axis,
            y_axis=y_axis,
        )
    return Presentation(
        type=chart_type,
        x_axis=x_axis,
        y_axis=y_axis,
        color_series=color_series,
        x_label=candidate.get("x_label"),
        y_label=candidate.get("y_label"),
        color_label=candidate.get("color_label"),
        title=title,
        description=candidate.get("description"),
    )


def _infer_extra_scatter(
    data: QueryData,
    default_title: str,
    primary: Presentation,
) -> Presentation | None:
    """Second view: scatter with numeric x vs primary y (e.g. n vs avg when bar is category vs avg)."""
    if primary.type not in {"bar", "line", "pie"}:
        return None
    numeric_cols = [c.key for c in data.columns if c.data_type == "number"]
    y_bar = primary.y_axis
    if y_bar not in numeric_cols:
        return None
    x_num = next((k for k in numeric_cols if k != y_bar), None)
    if x_num is None:
        return None
    cat = primary.x_axis
    color = cat if cat and cat not in {x_num, y_bar} else None
    return Presentation(
        type="scatter",
        x_axis=x_num,
        y_axis=y_bar,
        color_series=color,
        title=f"{default_title} (scatter)",
    )


def build_presentations(
    *,
    data: QueryData,
    candidates: list[dict[str, Any]] | None,
    title: str,
) -> list[Presentation]:
    """Validate chart specs against the real rows.

    ``candidates=None`` means no proposal was available (for example the model failed), so a
    chart is inferred from the data. An empty list means "no chart suits this result".
    """
    table_presentation = Presentation(
        type="table",
        x_axis=data.columns[0].key if data.columns else None,
        y_axis=next(
            (column.key for column in data.columns[1:] if column.data_type == "number"),
            None,
        ),
    )
    # Partial result sets cannot support trustworthy chart axes or aggregates.
    if data.truncated:
        return [table_presentation]

    presentations: list[Presentation] = []
    for cand in candidates or []:
        if cand.get("type") in {"table", "metric", "text"}:
            continue
        built = _presentation_from_spec(data=data, default_title=title, candidate=cand)
        if built and built.type in CHART_PRESENTATION_TYPES:
            presentations.append(built.model_copy(update={"source": "model"}))

    if not presentations and candidates is None and data.row_count > 1:
        inferred = _presentation_from_spec(
            data=data,
            default_title=title,
            candidate={},
        )
        if inferred and inferred.type in {"bar", "line", "pie", "scatter"}:
            inferred = inferred.model_copy(update={"source": "inferred"})
            presentations.append(inferred)
            extra = _infer_extra_scatter(data, title, inferred)
            if extra:
                presentations.append(extra.model_copy(update={"source": "inferred"}))

    if not presentations:
        presentations.append(table_presentation)
    return presentations


_KIND_NAMES = {"sankey": "sankey diagram", "histogram": "histogram", "stacked_bar": "stacked bar chart", "heatmap": "heatmap", "bar": "bar chart", "horizontal_bar": "horizontal bar chart", "line": "line chart", "pie": "pie chart",
               "area": "area chart", "scatter": "scatter plot"}

_ORDERED_NAME = re.compile(r"day|date|time|week|month|year|hour|age|band|range|decile|quartile|bin", re.IGNORECASE)
_ORDERED_VALUE = re.compile(r"^\s*(?:[<>]=?\s*)?\d+(?:\.\d+)?\s*(?:[-\u2013]\s*\d+(?:\.\d+)?|\+)?\s*[a-z%]*\s*$", re.IGNORECASE)
_RATE_NAME = re.compile(r"rate|percent|pct|share|ratio|average|avg|mean|median|per_|proportion|score|probability", re.IGNORECASE)
_COUNT_NAME = re.compile(r"count|patients|number|total|stays|days|events|^n$|^n_|_n$", re.IGNORECASE)


def _ordered_axis(data: QueryData, key: str) -> bool:
    """Whether the x column runs in a natural order (dates, numbers, bands such as 1-2, 3-5, 6+), so a line or area makes sense."""
    column = next((c for c in data.columns if c.key == key), None)
    if column is None:
        return False
    if column.data_type in {"date", "datetime", "number"} or _ORDERED_NAME.search(key):
        return True
    values = [str(row.get(key)) for row in data.rows if row.get(key) is not None]
    return bool(values) and all(_ORDERED_VALUE.match(v) for v in values)


def _additive(data: QueryData, key: str) -> bool:
    """Whether the measure is a count or total whose values add up to a whole, so a pie of shares is honest."""
    if _RATE_NAME.search(key) or not _COUNT_NAME.search(key):
        return False
    values = [_finite_number(row.get(key)) for row in data.rows]
    return all(v is not None and v >= 0 for v in values) and sum(v or 0 for v in values) > 0


# A scatter of one or two points says nothing a table does not; it needs at least this many points to be drawn.
MIN_SCATTER_POINTS = 5


def scatter_has_enough_points(data: QueryData, x: str | None, y: str | None) -> bool:
    return sum(1 for row in data.rows if _finite_number(row.get(x)) is not None and _finite_number(row.get(y)) is not None) >= MIN_SCATTER_POINTS


_HISTOGRAM = re.compile(r"\b(histograms?|distributions?|bins?|binned|bands?)\b", re.IGNORECASE)
_TREND = re.compile(r"\b(trend|over time|per day|each day|by day|daily|weekly|monthly|by month|by week|by year|change over|progress\w*|time course|trajector\w*|first and last|between day)\b", re.IGNORECASE)
_SHARE = re.compile(r"\b(percent\w*|proportion|share|breakdown|composition|distribution|how (?:were|was) .* counted|make[- ]?up|out of)\b", re.IGNORECASE)
_RANKING = re.compile(r"\b(top|highest|lowest|most|least|rank\w*|largest|smallest|longest|shortest|which (?:group|category|diagnosis))\b", re.IGNORECASE)
_RELATION = re.compile(r"\b(relationship|correlat\w*|associat\w*|against|versus|vs\.?|depend\w*|effect of|impact of|predict\w*)\b", re.IGNORECASE)
_COMPARE = re.compile(r"\b(compare|comparison|difference|differ\w*|between|each group|by group|by sex|by diagnosis|by category)\b", re.IGNORECASE)


# A graph the question names outright ("as a histogram", "a pie chart of ...", "show a heatmap"). The longer names come first
# and are removed from the text, so "stacked bar chart" is not also read as "bar chart".
_NAMED_CHARTS: tuple[tuple[str, re.Pattern], ...] = (
    ("stacked_bar", re.compile(r"\bstacked[- ]bar(?:s| chart| graph| plot)?\b", re.IGNORECASE)),
    ("horizontal_bar", re.compile(r"\bhorizontal[- ]bar(?:s| chart| graph| plot)?\b", re.IGNORECASE)),
    ("histogram", re.compile(r"\bhistograms?\b", re.IGNORECASE)),
    ("heatmap", re.compile(r"\bheat[- ]?maps?\b", re.IGNORECASE)),
    ("sankey", re.compile(r"\bsankey(?: diagrams?| charts?)?\b", re.IGNORECASE)),
    ("pie", re.compile(r"\b(?:pie|donut|doughnut)(?:s| charts?| graphs?| plots?)?\b", re.IGNORECASE)),
    ("scatter", re.compile(r"\bscatter(?:[- ]?plots?| charts?| graphs?)?\b", re.IGNORECASE)),
    ("area", re.compile(r"\barea (?:charts?|graphs?|plots?)\b", re.IGNORECASE)),
    ("line", re.compile(r"\bline (?:charts?|graphs?|plots?)\b", re.IGNORECASE)),
    ("bar", re.compile(r"\bbar (?:charts?|graphs?|plots?)\b|\bbars\b", re.IGNORECASE)),
)


def requested_chart_kinds(question: str | None) -> list[str]:
    """The chart types the question names outright, in the order they appear. When there are any, only those are drawn:
    the person chose the graph, so the usual set of four different charts is not added."""
    text = question or ""
    found: list[tuple[int, str]] = []
    for kind, pattern in _NAMED_CHARTS:
        match = pattern.search(text)
        if match:
            found.append((match.start(), kind))
            text = text[: match.start()] + " " * (match.end() - match.start()) + text[match.end():]
    return [kind for _, kind in sorted(found)]


def preferred_kinds(question: str | None) -> list[str]:
    """The chart kinds the wording of the question points at, best first. The words only reorder the menu in
    `fill_charts`; a kind the columns cannot draw is still skipped there."""
    text = question or ""
    order: list[str] = []
    if _HISTOGRAM.search(text):
        order += ["histogram", "bar"]
    if _TREND.search(text):
        order += ["line", "area", "bar"]
    if _RELATION.search(text):
        order += ["scatter", "bar"]
    if _RANKING.search(text):
        order += ["horizontal_bar", "bar"]
    if _SHARE.search(text):
        order += ["stacked_bar", "pie", "bar"]
    if _COMPARE.search(text):
        order += ["bar", "heatmap", "horizontal_bar"]
    return list(dict.fromkeys(order))


def _distinct(data: QueryData, key: str) -> int:
    return len({repr(row.get(key)) for row in data.rows})


def _spread(data: QueryData, key: str) -> float:
    """How much a measure varies across the rows (standard deviation over the mean size): 0 for a constant column."""
    values = [v for v in (_finite_number(row.get(key)) for row in data.rows) if v is not None]
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    deviation = (sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5
    return deviation / (abs(mean) or 1.0)


def _correlation(data: QueryData, a: str, b: str) -> float:
    pairs = [(x, y) for x, y in ((_finite_number(r.get(a)), _finite_number(r.get(b))) for r in data.rows)
             if x is not None and y is not None]
    if len(pairs) < 4:
        return 0.0
    mean_x, mean_y = sum(p[0] for p in pairs) / len(pairs), sum(p[1] for p in pairs) / len(pairs)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in pairs)
    var_x, var_y = sum((x - mean_x) ** 2 for x, _ in pairs), sum((y - mean_y) ** 2 for _, y in pairs)
    return cov / ((var_x * var_y) ** 0.5) if var_x > 0 and var_y > 0 else 0.0


def fill_charts(*, data: QueryData, presentations: list[Presentation], title: str, target: int = 4,
                question: str | None = None) -> list[Presentation]:
    """Tops the charts up to `target` different ones, choosing the views that show the answer best.

    The model's charts come first. What is missing is added in this order of usefulness, each validated against the real
    columns and never repeating another chart's type and axes:
      0. with two label columns: a grouped bar, a stacked bar (counts) and a heatmap of the two labels;
      1. a bar of every measure by group (one chart per measure, so a small table of several measures reads at a glance),
      2. a pie of shares for every count measure whose values add up to a whole,
      3. a scatter of two measures with one coloured point per group (how the groups sit against each other),
      4. a horizontal bar of every measure,
      5. a line and an area of every measure, first when the groups run in a natural order (dates, bands, ages), and
         otherwise only as a last resort, since a line across unordered groups says something false.
    Specialised charts (survival, forest) are left alone: a generic chart of those would mislead."""
    from .usefulness import enabled as filter_on

    named = requested_chart_kinds(question)
    if named and not (filter_on() or data.truncated or not data.rows):
        # The person named the graph: draw only that. If the table cannot make it, the usual set is used instead.
        only = _fill_charts(data=data, presentations=[p for p in presentations if p.type in named], title=title,
                            target=len(named), question=question, only=named)
        if only and all(p.type in named for p in only) and any(p.type in CHART_PRESENTATION_TYPES for p in only):
            return only
    return _fill_charts(data=data, presentations=presentations, title=title, target=target, question=question)


def _fill_charts(*, data: QueryData, presentations: list[Presentation], title: str, target: int, question: str | None,
                 only: list[str] | None = None) -> list[Presentation]:
    from .usefulness import enabled as filter_on

    if filter_on() or data.truncated or not data.rows:  # with the usefulness filter on, charts are only ever dropped
        return presentations
    # One chart of each type: the buttons that switch between the charts are named by type, so two bar charts would be
    # indistinguishable. (A type's best chart is the model's, then the first this function adds.)
    charts: list[Presentation] = []
    for p in presentations:
        if p.type == "scatter" and not scatter_has_enough_points(data, p.x_axis, p.y_axis):
            continue  # a scatter of a point or two: another kind of chart takes its place below
        if p.type in CHART_PRESENTATION_TYPES and all(p.type != c.type for c in charts):
            charts.append(p)
    if len(charts) >= target or any(p.type in {"kaplan_meier", "forest"} for p in charts):
        return charts or presentations
    numeric = [column.key for column in data.columns if column.data_type == "number"]
    if not numeric:
        return presentations
    labels = [column.key for column in data.columns if column.data_type != "number"]
    # A wide table (many columns, numbers and categories mixed): chart the columns that carry the most. Across: a
    # category with a readable number of values (2 to 20), else the first one. Measures: those that vary, most varied
    # first, skipping constants and running ids.
    # The category with the most values goes across (up to 24 fit), the next with at most 8 values splits it into series.
    readable = sorted((k for k in labels if 2 <= _distinct(data, k) <= 24), key=lambda k: -_distinct(data, k))
    x_axis = readable[0] if readable else (labels[0] if labels else data.columns[0].key)
    if x_axis in labels:
        labels = [x_axis, *[k for k in labels if k != x_axis]]
    row_count = len(data.rows)
    candidates = [key for key in numeric if key != x_axis]
    running_id = {k for k in candidates if row_count > 3 and _distinct(data, k) == row_count and re.search(r"(^|_)id$|index|rank", k, re.IGNORECASE)}
    varied = [k for k in candidates if k not in running_id and _spread(data, k) > 0]
    measures = sorted(varied, key=lambda k: -_spread(data, k)) if len(varied) > 3 else varied
    if not measures:
        measures = [k for k in candidates if k not in running_id] or candidates
    if not measures:
        return presentations
    if len(measures) > 3:  # many measures: the strongest pairs lead the scatters
        measures = measures[:6]
    names = {column.key: column.label for column in data.columns}
    seen = {(p.type, p.x_axis, p.y_axis, p.color_series) for p in charts}
    out = list(charts)

    def add(kind: str, x: str, y: str, color: str | None = None) -> None:
        if len(out) >= target:
            return
        title_text = (f"{names.get(y, y)} against {names.get(x, x)}, by {names.get(color, color)} (scatter plot)"
                      if kind == "scatter" and color else
                      f"{names.get(y, y)} against {names.get(x, x)} (scatter plot)" if kind == "scatter" else
                      f"{names.get(y, y)} by {names.get(x, x)} and {names.get(color, color)} ({_KIND_NAMES[kind]})" if color else
                      f"{names.get(y, y)} by {names.get(x, x)} ({_KIND_NAMES[kind]})")
        built = _presentation_from_spec(
            data=data, default_title=title,
            candidate={"type": kind, "x_axis": x, "y_axis": y, "color_series": color, "title": title_text,
                       "description": f"A {_KIND_NAMES[kind]} of {names.get(y, y)}."})
        if built is None or built.type != kind:
            return
        signature = (built.type, built.x_axis, built.y_axis, built.color_series)
        if signature in seen or any(built.type == c.type for c in out):
            return
        seen.add(signature)
        out.append(built.model_copy(update={"source": "inferred"}))

    ordered = _ordered_axis(data, x_axis)
    # A second category with few values splits the chart into series (grouped, stacked, heatmap).
    series = next((k for k in labels[1:] if 2 <= _distinct(data, k) <= 8), None)
    wanted = preferred_kinds(question)

    def positive(measure: str) -> bool:
        return any((_finite_number(row.get(measure)) or 0) > 0 for row in data.rows)

    def run(kind: str, *, ungated: bool = False) -> None:
        if kind == "bar":
            if series:
                add("bar", x_axis, measures[0], series)
            for measure in measures:
                add("bar", x_axis, measure)
        elif kind == "stacked_bar" and series:
            for measure in measures:
                if _additive(data, measure):
                    add("stacked_bar", x_axis, measure, series)
        elif kind == "histogram" and not series and row_count >= 5 and (ordered or kind in wanted):
            for measure in measures:
                if _additive(data, measure):
                    add("histogram", x_axis, measure)
                    break
        elif kind == "sankey" and series:
            for measure in measures:
                if _additive(data, measure):
                    add("sankey", x_axis, measure, series)
                    break
        elif kind == "heatmap" and series:
            add("heatmap", x_axis, measures[0], series)
        elif kind == "pie":
            for measure in measures:
                if _additive(data, measure) or (ungated and positive(measure)):
                    add("pie", x_axis, measure)
        elif kind == "scatter" and len(numeric) >= 2:
            pool = [k for k in numeric if k != x_axis and k not in running_id]
            pairs = sorted(((abs(_correlation(data, a, b)), a, b) for i, a in enumerate(pool) for b in pool[i + 1:]),
                           key=lambda t: -t[0])
            for _, a, b in pairs[:2]:  # the two strongest relationships between measures
                if scatter_has_enough_points(data, b, a):
                    add("scatter", b, a, x_axis if labels else None)
        elif kind == "horizontal_bar":
            for measure in measures:
                add("horizontal_bar", x_axis, measure)
        elif kind in {"line", "area"} and (ordered or kind in wanted or ungated):
            for measure in measures:
                add(kind, x_axis, measure)

    # What the question's wording points at goes first; then the usual order for this table's shape.
    usual = (["bar", "stacked_bar", "heatmap"] if series else []) + ["bar", "histogram", "pie", "scatter", "horizontal_bar", "line", "area"]
    if only:  # the question named the graph: only that one, however few charts that makes
        for kind in only:
            run(kind, ungated=True)
        return out
    for kind in dict.fromkeys([*wanted, *usual]):
        run(kind)
    # Still short of the target: whatever else the columns can draw, so the answer is never left with fewer charts.
    for kind in ("line", "area", "pie"):
        run(kind, ungated=True)
    return out


_SPECIAL_COLUMN = re.compile(r"(^|_)(ci|lcl|ucl|lower|upper|low|high|lo|hi|hr|rr|hazard|odds|survival|estimate)(_|$)|ci_(low|high|lower|upper)", re.IGNORECASE)


def widen_to_long(data: QueryData) -> tuple[QueryData, list[str]] | None:
    """A table with one column per measure as one row per measure and group, so the measures can be compared side by side.

    One row with several measures would chart as several single bars; a few rows (up to 6) with three or more measures on a
    comparable scale (for example 2 groups by 10 measures) chart as grouped bars: the measures across the bottom, one bar
    per group in each. Returns the long table (measure, group, value) and the pandas lines that make the same reshape of the
    verified query's result (used by the generated scripts); None when the table does not fit."""
    numeric = [c for c in data.columns if c.data_type == "number"]
    labels = [c for c in data.columns if c.data_type != "number"]
    rows = data.rows
    # Effect estimates with confidence limits and survival curves are charted by their own types, column by column.
    if any(_SPECIAL_COLUMN.search(c.key) for c in numeric):
        return None
    if data.truncated or not rows or len(rows) != data.row_count or len(rows) > 12 or len(rows) * len(numeric) > 60 or len(numeric) < 2:
        return None
    group = labels[0] if labels else None
    if len(rows) > 1:
        if len(numeric) < 3 or group is None or len({repr(r.get(group.key)) for r in rows}) != len(rows):
            return None
        sizes = []
        for c in numeric:
            values = [abs(v) for v in (_finite_number(r.get(c.key)) for r in rows) if v is not None]
            sizes.append(sum(values) / len(values) if values else 0.0)
        positive = [x for x in sizes if x > 0]
        if not positive or max(positive) / min(positive) > 30:  # measures on very different scales would hide each other
            return None
    elif any(_finite_number(rows[0].get(c.key)) is None for c in numeric):
        return None
    taken = {c.key for c in data.columns}
    measure_key = next(k for k in ("measure", "measure_name", "measure_label") if k not in taken)
    value_key = next(k for k in ("value", "measure_value", "amount") if k not in taken)
    from sql_agent.state import ColumnDefinition

    columns = [ColumnDefinition(key=measure_key, label="Measure", data_type="string")]
    if len(rows) > 1 and group is not None:
        columns.append(ColumnDefinition(key=group.key, label=group.label, data_type="string"))
    columns.append(ColumnDefinition(key=value_key, label="Value", data_type="number"))
    long_rows = []
    for c in numeric:
        for row in rows:
            value = _finite_number(row.get(c.key))
            if value is None:
                continue
            item = {measure_key: c.label}
            if len(rows) > 1 and group is not None:
                item[group.key] = row.get(group.key)
            item[value_key] = row.get(c.key)
            long_rows.append(item)
    if not long_rows:
        return None
    long = QueryData(columns=columns, rows=long_rows, row_count=len(long_rows), truncated=False)
    names = {c.key: c.label for c in numeric}
    ids = f"id_vars={[group.key]!r}, " if len(rows) > 1 and group is not None else ""
    lines = [
        f"df = df.melt({ids}value_vars={[c.key for c in numeric]!r}, var_name={measure_key!r}, value_name={value_key!r})",
        f"df[{measure_key!r}] = df[{measure_key!r}].map({names!r})",
    ]
    return long, lines
