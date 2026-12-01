"""Turns an executed query into the FinalResult the API returns: typed columns, display values, the answer card and its
charts.
"""
from __future__ import annotations

import re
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


TITLE_LIMIT = 80


def clip_title(text: str, limit: int = TITLE_LIMIT) -> str:
    """A title of at most `limit` characters, cut at a word boundary (with an ellipsis), never in the middle of a word."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if text[limit - 1] != " " and " " in cut:  # the cut would fall inside a word: back up to the last space
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-–—(") + "…"


def _build_answer_and_presentations(
    *,
    question: str,
    data: QueryData,
    generation: dict[str, Any],
) -> tuple[Answer, list[Presentation]]:
    title = clip_title(generation.get("answer_title") or question)
    summary = generation.get("explanation")

    if data.row_count == 0:
        return (
            Answer(type="text", title=title, summary=generation.get("empty_note") or (
                "No rows matched this question. Every row was removed by the conditions in the question, "
                "so there is nothing to show."), display_value="No matching rows"),
            [Presentation(type="text")],
        )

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


def _without_duplicate_rows(execution: dict[str, Any]) -> dict[str, Any]:
    """Rows that repeat another row in every column are shown once (a join that fans out can return the same row three
    times). Order is kept, and a table with no repeats is returned as it is."""
    rows = execution.get("rows")
    if not isinstance(rows, list) or len(rows) < 2:
        return execution
    seen: set[str] = set()
    unique = []
    for row in rows:
        key = repr(sorted(row.items(), key=lambda item: str(item[0]))) if isinstance(row, dict) else repr(row)
        if key not in seen:
            seen.add(key)
            unique.append(row)
    if len(unique) == len(rows):
        return execution
    return {**execution, "rows": unique, "row_count": len(unique)}


def build_success_final_result(
    *,
    question: str,
    sql: str | None,
    tables_used: list[str],
    execution: dict[str, Any],
    generation: dict[str, Any],
    task_type: str = "both",
) -> FinalResult:
    """The FinalResult for a query that ran: answer card, data table, chart suggestions and metadata (SQL, counted_by,
    assumptions).
    """
    execution = _without_duplicate_rows(execution)
    data = _execution_to_query_data(execution)
    answer, presentations = _build_answer_and_presentations(
        question=question,
        data=data,
        generation=generation,
    )
    primary = presentations[0] if presentations else None
    assumptions = _assumptions_from_generation(generation)
    how_computed = generation.get("how_computed")
    if how_computed is None and sql:  # free SQL: read it from the SQL that ran
        from question.answer_explanation import explain_answer

        how_computed = explain_answer(question, sql, None, None, generation.get("assumptions"), generation.get("explanation"))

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
            assumptions=assumptions,
            verified=True,
            counted_by=generation.get("counted_by"),
            denominator=generation.get("denominator"),
            key_columns=list(generation.get("key_columns") or []),
            n_column=generation.get("n_column"),
            how_computed=how_computed,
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
    """The FinalResult for a question that could not be answered, carrying the error and any SQL and assumptions found so
    far.
    """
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


def format_clarification(raw: str | list[str]) -> str:
    """A clarification as readable Markdown: one question on its own, or a numbered list when it asks several things.

    `raw` may be one string (possibly two questions run together, or already bulleted) or a list of questions. Each
    question ends at its question mark; a part without one is kept as its own item. Repeats are dropped."""
    pieces = [raw] if isinstance(raw, str) else list(raw)
    questions: list[str] = []
    for piece in pieces:
        for line in str(piece or "").replace("\r\n", "\n").split("\n"):
            line = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", "", line).strip()
            for part in re.split(r"(?<=\?)\s+", line):
                part = part.strip()
                if part and part not in questions:
                    questions.append(part)
    if not questions:
        return "Could you add a little more detail to your question?"
    if len(questions) == 1:
        return questions[0]
    numbered = "\n".join(f"{number}. {text}" for number, text in enumerate(questions, 1))
    return f"A few details would help me answer this correctly:\n\n{numbered}\n\nAdd your choices to the question and ask again."


def build_clarification_final_result(
    *,
    question: str,
    clarification_question: str | list[str],
    generation: dict[str, Any],
    task_type: str = "both",
) -> FinalResult:
    """The FinalResult when the writer needs the user to say more (or the dataset has no such column)."""
    return FinalResult(
        status="clarification_required",
        question=question,
        task_type=task_type,
        clarification_question=format_clarification(clarification_question),
        metadata=QueryMetadata(
            sql=generation.get("sql"),
            tables_used=list(generation.get("tables_used") or []),
            assumptions=_assumptions_from_generation(generation),
            verified=False,
        ),
    )
