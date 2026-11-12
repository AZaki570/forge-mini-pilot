"""Deterministic chart validation for the visualization agent.

The visualization agent proposes chart specs from a data-free profile of the SQL
result. Everything here checks those proposals against the real rows on the server,
so an invalid or hallucinated spec degrades to a table instead of a broken chart.
"""
from __future__ import annotations

import math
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
        "kaplan_meier",
        "forest",
    }
)


def _coerce_presentation_dict(raw: Any) -> dict[str, Any]:
    if hasattr(raw, "model_dump"):
        return raw.model_dump()
    return dict(raw) if isinstance(raw, dict) else {}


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
    if chart_type in {"stacked_bar", "heatmap"} and data_types.get(color_series) == "number":
        color_series = None
    if chart_type == "pie" and color_series:
        chart_type = "bar"
    if chart_type in {"stacked_bar", "heatmap"}:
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
                or len(x_values) > 8
                or len(series_values) > 8
            ):
                chart_type = "table"
            elif chart_type == "stacked_bar" and not (
                has_multiple_x_values
                and has_multiple_series_values
                and has_grouped_x_values
            ):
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
