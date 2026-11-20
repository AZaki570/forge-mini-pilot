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


def _build_answer_and_presentations(
    *,
    question: str,
    data: QueryData,
    generation: dict[str, Any],
) -> tuple[Answer, list[Presentation]]:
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
            [Presentation(type="metric")],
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
                [Presentation(type="metric")],
            )

    # Charts are not the SQL agent's job: the visualization agent proposes them from
    # this result. Until it runs, the answer is plain tabular data.
    presentations = [
        Presentation(
            type="table",
            x_axis=data.columns[0].key if data.columns else None,
            y_axis=next(
                (c.key for c in data.columns[1:] if c.data_type == "number"),
                None,
            ),
        )
    ]
    return (
        Answer(
            type="table",
            title=title,
            summary=summary,
        ),
        presentations,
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
    task_type: str = "both",
) -> FinalResult:
    data = _execution_to_query_data(execution)
    answer, presentations = _build_answer_and_presentations(
        question=question,
        data=data,
        generation=generation,
    )
    primary = presentations[0] if presentations else None

    return FinalResult(
        status="success",
        question=question,
        task_type=task_type,
        answer=answer,
        data=data,
        presentation=primary,
        presentations=[],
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
    task_type: str = "both",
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
    task_type: str = "both",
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
