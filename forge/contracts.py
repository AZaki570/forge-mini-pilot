"""Shared data shapes passed between pipeline stages. Replace a stage by matching these types."""
from typing import Callable, Literal

from pydantic import BaseModel

Unit = Literal["patients", "days", "percent", "value", "text"]
Scalar = int | float | str | bool


class AgentReply(BaseModel):
    code: str
    unit: Unit
    columns_used: list[str] = []
    assumptions: list[str] = []
    question_is_ambiguous: bool = False
    interpretations: list[str] = []


class RunResult(BaseModel):
    ok: bool
    answer: Scalar | None = None
    error: str | None = None
    column_summary: dict[str, list[float]] = {}  # column -> [min, max]


class Attempt(BaseModel):
    agent: Literal["writer", "checker"]
    reply: AgentReply
    run: RunResult
    columns_in_code: list[str]


class Verdict(BaseModel):
    status: Literal["pass", "unclear", "retry"]
    reason: str  # full detail, for the clinician and logs
    feedback: str = ""  # sent back to the agents on retry: never patient values or the other agent's answer
    answer: Scalar | None = None
    interpretations: list[str] = []


class Answer(BaseModel):
    status: Literal["pass", "unclear", "cannot_verify"]
    message: str
    answer: Scalar | None = None
    code: str | None = None
    attempts: int


Agent = Callable[[str, str, str | None], AgentReply]  # (question, brief, feedback)
