from __future__ import annotations

from typing import Any, Literal

from .state import (
    Answer,
    ColumnDefinition,
    FinalResult,
    Presentation,
    QueryData,
    QueryMetadata,
)


def _infer_data_type(
    value: Any,
) -> Literal["string", "number", "boolean", "date", "datetime"]:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "string"


def _format_display_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _execution_to_query_data(execution: dict[str, Any]) -> QueryData:
    column_names = list(execution.get("columns") or [])
    rows = list(execution.get("rows") or [])

    columns: list[ColumnDefinition] = []
    for name in column_names:
        sample = next((row.get(name) for row in rows if name in row), None)
        columns.append(
            ColumnDefinition(
                key=name,
                label=name.replace("_", " ").title(),
                data_type=_infer_data_type(sample),
            )
        )

    return QueryData(
        columns=columns,
        rows=rows,
        row_count=int(execution.get("row_count") or len(rows)),
        truncated=bool(execution.get("truncated")),
    )


def _build_answer_and_presentation(
    *,
    question: str,
    data: QueryData,
    generation: dict[str, Any],
    task_type: str,
) -> tuple[Answer, Presentation]:
    title = generation.get("answer_title") or question
    summary = generation.get("explanation")

    if data.row_count == 1 and len(data.columns) == 1:
        column = data.columns[0].key
        value = data.rows[0].get(column)
        return (
            Answer(
                type="metric",
                title=title,
                summary=summary,
                value=value,
                unit=None,
                display_value=_format_display_value(value),
            ),
            Presentation(type="metric"),
        )

    if data.row_count == 1 and len(data.columns) >= 1:
        numeric_cols = [c for c in data.columns if c.data_type == "number"]
        if len(numeric_cols) == 1:
            column = numeric_cols[0].key
            value = data.rows[0].get(column)
            return (
                Answer(
                    type="metric",
                    title=title,
                    summary=summary,
                    value=value,
                    unit=None,
                    display_value=_format_display_value(value),
                ),
                Presentation(type="metric"),
            )

    presentation = None
    if (
        task_type in {"visualization_only", "both"}
        and data.row_count > 1
        and not data.truncated
    ):
        candidate = generation.get("presentation") or {}
        if hasattr(candidate, "model_dump"):
            candidate = candidate.model_dump()
        keys = {column.key for column in data.columns}
        numeric_keys = {column.key for column in data.columns if column.data_type == "number"}
        x_axis = candidate.get("x_axis") if isinstance(candidate, dict) else None
        y_axis = candidate.get("y_axis") if isinstance(candidate, dict) else None
        color_series = candidate.get("color_series") if isinstance(candidate, dict) else None
        if x_axis not in keys:
            x_axis = next((column.key for column in data.columns if column.key not in numeric_keys), None)
        if y_axis not in numeric_keys:
            y_axis = next((column.key for column in data.columns if column.key != x_axis and column.key in numeric_keys), None)
        if x_axis is None and len(data.columns) > 1:
            x_axis = next((column.key for column in data.columns if column.key != y_axis), None)
        chart_type = candidate.get("type") if isinstance(candidate, dict) else None
        if chart_type not in {"bar", "line", "pie", "scatter"}:
            chart_type = "bar"
        if color_series not in keys or color_series in {x_axis, y_axis}:
            color_series = (
                next(
                    (column.key for column in data.columns if column.key not in {x_axis, y_axis}),
                    None,
                )
                if len(data.columns) == 3
                else None
            )
        if chart_type == "pie" and color_series:
            # ECharts pie charts do not encode the extra series dimension. A
            # grouped bar chart preserves it instead of silently dropping it.
            chart_type = "bar"
        chart_dimensions = [x_axis]
        if color_series and chart_type != "scatter":
            chart_dimensions.append(color_series)
        if chart_type != "scatter" and x_axis and y_axis:
            category_keys = [
                tuple(repr(row.get(key)) for key in chart_dimensions)
                for row in data.rows
            ]
            # The chart renderer maps one row to each category/series pair.
            # Fall back to the table if the SQL result has ambiguous duplicates.
            if len(category_keys) != len(set(category_keys)):
                chart_type = "table"
        if x_axis and y_axis:
            if chart_type == "table":
                presentation = Presentation(
                    type="table",
                    x_axis=x_axis,
                    y_axis=y_axis,
                )
            else:
                presentation = Presentation(
                    type=chart_type,
                    x_axis=x_axis,
                    y_axis=y_axis,
                    color_series=color_series,
                    x_label=(candidate.get("x_label") if isinstance(candidate, dict) else None),
                    y_label=(candidate.get("y_label") if isinstance(candidate, dict) else None),
                    color_label=(candidate.get("color_label") if isinstance(candidate, dict) else None),
                    title=(candidate.get("title") if isinstance(candidate, dict) else None) or title,
                    description=(candidate.get("description") if isinstance(candidate, dict) else None),
                )

    if presentation is None:
        presentation = Presentation(
            type="table",
            x_axis=data.columns[0].key if data.columns else None,
            y_axis=next(
                (column.key for column in data.columns[1:] if column.data_type == "number"),
                None,
            ),
        )

    return (
        Answer(
            type="table",
            title=title,
            summary=summary,
        ),
        presentation,
    )


def _assumptions_from_generation(generation: dict[str, Any]) -> list[str]:
    assumptions = list(generation.get("assumptions") or [])
    explanation = generation.get("explanation")
    if explanation and explanation not in assumptions:
        assumptions = [explanation, *assumptions]
    return assumptions


def build_success_final_result(
    *,
    question: str,
    sql: str | None,
    tables_used: list[str],
    execution: dict[str, Any],
    generation: dict[str, Any],
    task_type: str = "sql_only",
) -> FinalResult:
    data = _execution_to_query_data(execution)
    answer, presentation = _build_answer_and_presentation(
        question=question,
        data=data,
        generation=generation,
        task_type=task_type,
    )

    return FinalResult(
        status="success",
        question=question,
        task_type=task_type,
        answer=answer,
        data=data,
        presentation=presentation,
        metadata=QueryMetadata(
            sql=sql,
            tables_used=tables_used,
            assumptions=_assumptions_from_generation(generation),
            verified=True,
            counted_by=generation.get("counted_by"),
            denominator=generation.get("denominator"),
            key_columns=list(generation.get("key_columns") or []),
            n_column=generation.get("n_column"),
        ),
    )


def build_error_final_result(
    *,
    question: str,
    error: str,
    sql: str | None = None,
    generation: dict[str, Any] | None = None,
    task_type: str = "sql_only",
) -> FinalResult:
    generation = generation or {}
    return FinalResult(
        status="error",
        question=question,
        task_type=task_type,
        error=error,
        metadata=QueryMetadata(
            sql=sql,
            tables_used=list(generation.get("tables_used") or []),
            assumptions=_assumptions_from_generation(generation),
            verified=False,
        ),
    )


def build_clarification_final_result(
    *,
    question: str,
    clarification_question: str,
    generation: dict[str, Any],
    task_type: str = "sql_only",
) -> FinalResult:
    return FinalResult(
        status="clarification_required",
        question=question,
        task_type=task_type,
        clarification_question=clarification_question,
        metadata=QueryMetadata(
            sql=generation.get("sql"),
            tables_used=list(generation.get("tables_used") or []),
            assumptions=_assumptions_from_generation(generation),
            verified=False,
        ),
    )
