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

    x_axis = data.columns[0].key if data.columns else None
    y_axis = (
        data.columns[1].key
        if len(data.columns) > 1 and data.columns[1].data_type == "number"
        else None
    )
    presentation_type: Literal[
        "metric", "table", "bar", "line", "pie", "text"
    ] = "table"
    if y_axis and data.row_count > 1:
        presentation_type = "bar"

    return (
        Answer(
            type="table",
            title=title,
            summary=summary,
        ),
        Presentation(type=presentation_type, x_axis=x_axis, y_axis=y_axis),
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
) -> FinalResult:
    data = _execution_to_query_data(execution)
    answer, presentation = _build_answer_and_presentation(
        question=question,
        data=data,
        generation=generation,
    )

    return FinalResult(
        status="success",
        question=question,
        answer=answer,
        data=data,
        presentation=presentation,
        metadata=QueryMetadata(
            sql=sql,
            tables_used=tables_used,
            assumptions=_assumptions_from_generation(generation),
            verified=True,
        ),
    )


def build_error_final_result(
    *,
    question: str,
    error: str,
    sql: str | None = None,
    generation: dict[str, Any] | None = None,
) -> FinalResult:
    generation = generation or {}
    return FinalResult(
        status="error",
        question=question,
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
) -> FinalResult:
    return FinalResult(
        status="clarification_required",
        question=question,
        clarification_question=clarification_question,
        metadata=QueryMetadata(
            sql=generation.get("sql"),
            tables_used=list(generation.get("tables_used") or []),
            assumptions=_assumptions_from_generation(generation),
            verified=False,
        ),
    )
