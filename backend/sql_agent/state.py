"""Data shapes: the FinalResult the API returns, the writer's structured reply (SQLResponse) and the workflow state.
"""
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field


# --- API / final user-facing result ---

# What one answer counts. Patients, ICU stays and patient-days differ once a
# patient has several stays or several days, so every answer must say which.
CountedBy = Literal["patients", "icu_stays", "patient_days", "percent", "value", "text"]
Denominator = Literal["patients", "icu_stays", "patient_days"]


class ColumnDefinition(BaseModel):
    """One result column: its key, label and display type."""
    key: str
    label: str
    data_type: Literal["string", "number", "boolean", "date", "datetime"]


class Evidence(BaseModel):
    """One excerpt of the dataset documentation (a preparation notebook or the research paper) an answer was written from."""
    rank: int
    source_type: str  # "notebook" or "research_paper"
    source_name: str
    section: str
    columns: str | None = None
    excerpt: str
    cited: bool = False  # the answer cites this excerpt by its number


class QueryData(BaseModel):
    """The result table: columns, rows (capped), row count and whether it was cut off."""
    columns: list[ColumnDefinition] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False


class Answer(BaseModel):
    """The headline of the answer: a metric, table, chart or text, with a title and a summary line."""
    type: Literal["metric", "table", "chart", "text"]
    title: str
    summary: str | None = None
    value: str | int | float | bool | None = None
    unit: str | None = None
    display_value: str | None = None


class Presentation(BaseModel):
    # How to draw the answer: chart type, axes, series and bounds (axes name result columns).
    # A comment, not a docstring: docstrings become part of the schema sent to the model.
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
        "sankey",
        "histogram",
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


class MethodReport(BaseModel):
    """What one of the two methods did on the last round. Names and counts only, never patient values."""

    name: str
    kind: Literal["sql_agent", "pandas_check", "pandas_writer", "sql_check"]
    outcome: Literal["answered", "failed"]
    detail: str | None = None
    unit: str | None = None
    shape: Literal["single value", "table"] | None = None
    rows: int | None = None
    columns_used: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    # The code that ran (SQL or pandas), so a reviewer can read what each method did.
    code: str | None = None


class RoundReport(BaseModel):
    """One cross-check round, reduced to its number, the kind of difference and a value-free summary."""
    round: int
    category: str
    summary: str


class CrossCheck(BaseModel):
    """Result of the independent second check. Separate from `verified`,
    which only means the SQL passed the safety check and ran."""

    status: Literal["agreed", "disagreed", "not_checked"]
    reason: str | None = None
    rounds: int = 0
    interpretations: list[str] = Field(default_factory=list)
    # Filled when the answer could not be verified, so the clinician can see what happened.
    category: str | None = None
    explanation: str | None = None
    methods: list[MethodReport] = Field(default_factory=list)
    attempts: list[RoundReport] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    note: str | None = None


class HowComputedColumn(BaseModel):
    """A column the answer used: its dictionary meaning and what it was used for."""
    name: str
    meaning: str
    level: str | None = None
    used_for: str


class HowComputed(BaseModel):
    """How the answer was computed, in plain language: built in code, no model call, no data values."""

    method: str
    summary: str
    steps: list[str] = Field(default_factory=list)
    columns: list[HowComputedColumn] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    checked_by: str | None = None


class Reused(BaseModel):
    """Set when a stored, verified answer was returned without asking the models."""

    at: str  # ISO-8601 time the answer was stored
    calls_saved: int | None = None
    tokens_saved: int | None = None


class QueryMetadata(BaseModel):
    """Everything about the answer that is not the answer itself: SQL, grain, assumptions, cross-check, explanation,
    reuse.
    """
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
    how_computed: HowComputed | None = None
    reused: Reused | None = None


class FinalResult(BaseModel):
    """The one object the API returns for a question: status, answer, data, charts and metadata. `parts` holds the other
    answers of a question that was split.
    """
    status: Literal["success", "error", "clarification_required"]
    question: str
    task_type: Literal["both"] | None = "both"
    answer: Answer | None = None
    data: QueryData | None = None
    # Set when the charts need the table reshaped (a one-row table with one column per measure becomes one row per
    # measure); the charts' axes name the columns of this table, and `data` stays the answer as the query returned it.
    chart_data: QueryData | None = None
    # True when the question named the chart to draw and only that chart (not the usual set of four) was made.
    chart_requested: bool = False
    # Set on an answer taken from the dataset documentation instead of the data: the excerpts it was written from.
    evidence: list[Evidence] = Field(default_factory=list)
    presentation: Presentation | None = None
    presentations: list[Presentation] = Field(default_factory=list)
    metadata: QueryMetadata | None = None
    error: str | None = None
    clarification_question: str | None = None
    # When a question with several parts could not be answered whole, each part is answered and cross-checked on its
    # own: the first verified part is this result, and the other parts (verified or not, each with its own `question`,
    # `status` and `metadata.cross_check`) are listed here. Empty for every ordinary answer.
    parts: list["FinalResult"] = Field(default_factory=list)


# --- Generator structured output (internal) ---


class SQLResponse(BaseModel):
    # The writer's structured reply: SQL plus a title, a one-line explanation, assumptions and what is counted. Kept short because each field costs reply time.
    # (a comment, not a docstring: a docstring would be sent to the model in the schema)
    # The question and the tables used are filled in by the workflow (from the request and the validated SQL), so the
    # model is not asked to write them: every field it writes costs reply time.
    status: Literal["success", "error", "clarification_required"]
    sql: str | None = None
    error: str | None = None
    clarification_question: str | None = None
    explanation: str | None = Field(
        default=None,
        description="One short sentence (at most 25 words) on what the SQL computes.",
    )
    answer_title: str | None = Field(
        default=None,
        description="Title for the answer card, at most 8 words.",
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="At most 2 short phrases for real assumptions (definitions, grain). Empty list when there are none.",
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


class TaskClassification(BaseModel):
    task_type: Literal["both"]


class SQLAgentOutput(BaseModel):
    """Workflow result for API consumers."""

    result: FinalResult


class SQLAgentState(TypedDict, total=False):
    """The workflow's working state, passed between the generate, verify, execute and finalize steps."""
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
    # Value-free note from the independent cross-check when a previous round disagreed.
    cross_check_feedback: str | None
    execution_results: dict[str, Any] | None
    # Normalised text of every SQL that failed verification or execution, mapped to the error it hit. A retry that
    # returns one of these again is not verified a second time; `identical_retry` counts such repeats in a row.
    failed_sql: dict[str, str]
    identical_retry: int
    # The model stood by SQL that only the heuristic grain check objected to: verify it without that check.
    grain_accepted: bool
