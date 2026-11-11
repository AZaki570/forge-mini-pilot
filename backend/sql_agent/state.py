from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field


# --- API / final user-facing result ---

# What one answer counts. Patients, ICU stays and patient-days differ once a
# patient has several stays or several days, so every answer must say which.
CountedBy = Literal["patients", "icu_stays", "patient_days", "percent", "value", "text"]
Denominator = Literal["patients", "icu_stays", "patient_days"]


class ColumnDefinition(BaseModel):
    key: str
    label: str
    data_type: Literal["string", "number", "boolean", "date", "datetime"]


class QueryData(BaseModel):
    columns: list[ColumnDefinition] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False


class Answer(BaseModel):
    type: Literal["metric", "table", "chart", "text"]
    title: str
    summary: str | None = None
    value: str | int | float | bool | None = None
    unit: str | None = None
    display_value: str | None = None


class Presentation(BaseModel):
    type: Literal["metric", "table", "bar", "line", "pie", "scatter", "text"]
    x_axis: str | None = None
    y_axis: str | None = None
    color_series: str | None = None
    x_label: str | None = None
    y_label: str | None = None
    color_label: str | None = None
    title: str | None = None
    description: str | None = None


class CrossCheck(BaseModel):
    """Result of the independent second check. Separate from `verified`,
    which only means the SQL passed the safety check and ran."""

    status: Literal["agreed", "disagreed", "not_checked"]
    reason: str | None = None
    rounds: int = 0
    interpretations: list[str] = Field(default_factory=list)


class QueryMetadata(BaseModel):
    sql: str | None = None
    tables_used: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    verified: bool = False
    counted_by: CountedBy | None = None
    denominator: Denominator | None = None
    key_columns: list[str] = Field(default_factory=list)
    n_column: str | None = None
    cross_check: CrossCheck | None = None
    # Server-side id of an answer both checks agreed on; the only way to save it as an example.
    answer_id: str | None = None


class FinalResult(BaseModel):
    status: Literal["success", "error", "clarification_required"]
    question: str
    task_type: Literal["sql_only", "visualization_only", "both"] | None = None
    answer: Answer | None = None
    data: QueryData | None = None
    presentation: Presentation | None = None
    metadata: QueryMetadata | None = None
    error: str | None = None
    clarification_question: str | None = None


# --- Generator structured output (internal) ---


class SQLResponse(BaseModel):
    query: str | None = None
    status: Literal["success", "error", "clarification_required"]
    sql: str | None = None
    tables_used: list[str] = Field(default_factory=list)
    error: str | None = None
    clarification_question: str | None = None
    explanation: str | None = Field(
        default=None,
        description="Why this SQL answers the question; used for answer.summary and assumptions.",
    )
    answer_title: str | None = Field(
        default=None,
        description="Short title for the answer card shown to the user.",
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="Explicit analytical assumptions (definitions, grain, filters).",
    )
    counted_by: CountedBy | None = Field(
        default=None,
        description="What the answer counts: patients, icu_stays, patient_days, percent, value or text.",
    )
    denominator: Denominator | None = Field(
        default=None,
        description="For a percent: what it is a percent of.",
    )
    key_columns: list[str] = Field(
        default_factory=list,
        description="Output names of the grouping columns, in order.",
    )
    n_column: str | None = Field(
        default=None,
        description="Output name of the per-group count column for grouped means, medians or percents.",
    )
    presentation: Presentation | None = Field(
        default=None,
        description="Chart data mapping and display metadata for visualization requests.",
    )


class TaskClassification(BaseModel):
    task_type: Literal["sql_only", "visualization_only", "both"]


class SQLAgentOutput(BaseModel):
    """Workflow result for API consumers."""

    result: FinalResult


class SQLAgentState(TypedDict, total=False):
    question: str
    task_type: Literal["sql_only", "visualization_only", "both"]
    dataset: Any
    data_dictionary: Any
    sql: str | None
    generation_response: dict[str, Any] | None
    validation: dict[str, Any] | None
    execution: dict[str, Any] | None
    attempts: int
    error: str | None
    status: Literal["running", "success", "error", "clarification_required"]
    final_response: FinalResult | None
    # Value-free note from the independent cross-check when a previous round disagreed.
    cross_check_feedback: str | None
    execution_results: dict[str, Any] | None
