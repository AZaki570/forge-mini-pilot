"""Shared data shapes passed between pipeline stages. Replace a stage by matching these types."""
from typing import Callable, Literal

from pydantic import BaseModel

Unit = Literal["patients", "icu_stays", "days", "percent", "value", "text"]  # "days" = patient-days
Denominator = Literal["patients", "icu_stays", "days"]
Scalar = int | float | str | bool
VerdictCategory = Literal["ok", "failed_run", "ambiguous", "unit", "denominator", "shape",
                          "groups", "counts", "values", "columns", "sanity"]


class AgentReply(BaseModel):
    code: str
    unit: Unit
    denominator: Denominator | None = None  # what a percent is out of
    key_columns: list[str] = []  # grouping columns of a table answer, in order
    n_column: str | None = None  # per-group count column of a table answer
    columns_used: list[str] = []
    assumptions: list[str] = []
    question_is_ambiguous: bool = False
    interpretations: list[str] = []


class Table(BaseModel):
    """A small result table: column names and one dict per row. Blank cells are None."""
    columns: list[str]
    rows: list[dict[str, Scalar | None]]


class RunResult(BaseModel):
    ok: bool
    answer: Scalar | Table | None = None
    error: str | None = None
    column_summary: dict[str, list[float]] = {}  # column -> [min, max]


class Attempt(BaseModel):
    agent: Literal["writer", "checker"]
    reply: AgentReply
    run: RunResult
    columns_in_code: list[str]


class Verdict(BaseModel):
    status: Literal["pass", "unclear", "retry"]
    category: VerdictCategory = "ok"  # what kind of problem, for value-free messages
    reason: str  # full detail, for the clinician and logs
    feedback: str = ""  # sent back to the agents on retry: never patient values or the other agent's answer
    answer: Scalar | Table | None = None
    interpretations: list[str] = []


class Answer(BaseModel):
    status: Literal["pass", "unclear", "cannot_verify"]
    message: str
    answer: Scalar | Table | None = None
    code: str | None = None
    attempts: int


Agent = Callable[[str, str, str | None], AgentReply]  # (question, brief, feedback)
