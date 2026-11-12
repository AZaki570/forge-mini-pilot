from typing import Any, Literal, TypedDict

from pydantic.json_schema import SkipJsonSchema
from pydantic import BaseModel, Field


# --- API / final user-facing result ---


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
    type: Literal[
        "metric",
        "table",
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
        "text",
    ]
    x_axis: str | None = None
    y_axis: str | None = None
    color_series: str | None = None
    x_label: str | None = None
    y_label: str | None = None
    color_label: str | None = None
    lower_bound: str | None = Field(
        default=None,
        description="Returned column with the lower confidence bound for a forest plot or survival curve.",
    )
    upper_bound: str | None = Field(
        default=None,
        description="Returned column with the upper confidence bound for a forest plot or survival curve.",
    )
    reference_value: float | None = Field(
        default=None,
        description="Forest-plot null/reference value, such as 1 for a ratio or 0 for a difference.",
    )
    log_scale: bool = Field(
        default=False,
        description="Use a logarithmic estimate axis for positive ratio measures in a forest plot.",
    )
    title: str | None = None
    description: str | None = None
    source: Literal["model", "inferred"] | None = Field(
        default=None,
        description="Who chose this chart: the visualization model, or the data-based fallback.",
    )
    # Set by the visualization stage after validation. Hidden from the model's output schema.
    python_code: SkipJsonSchema[str | None] = None
    python_code_seaborn: SkipJsonSchema[str | None] = None


class QueryMetadata(BaseModel):
    sql: str | None = None
    tables_used: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    verified: bool = False


class FinalResult(BaseModel):
    status: Literal["success", "error", "clarification_required"]
    question: str
    task_type: Literal["both"] | None = "both"
    answer: Answer | None = None
    data: QueryData | None = None
    presentation: Presentation | None = None
    presentations: list[Presentation] = Field(default_factory=list)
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


class TaskClassification(BaseModel):
    task_type: Literal["both"]


class SQLAgentOutput(BaseModel):
    """Workflow result for API consumers."""

    result: FinalResult


class SQLAgentState(TypedDict, total=False):
    question: str
    task_type: Literal["both"]
    conversation_history: list[dict[str, str]]
    scope_note: str | None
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
    execution_results: dict[str, Any] | None
