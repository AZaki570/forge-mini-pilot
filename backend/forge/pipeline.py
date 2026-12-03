"""Runs writer and checker, executes both in the sandbox, asks the referee, retries."""
import pandas as pd

from forge.brief import build_brief, dataset_facts
from forge.contracts import Agent, AgentReply, Answer, Attempt, RunResult
from forge.prep import ColumnInfo
from forge.referee import referee
from forge.sql import SQLRunner
from forge.sandbox import Sandbox, columns_in_code

CLARIFY_MESSAGE = "Your question can mean more than one thing. Which do you mean?"
CANNOT_VERIFY_MESSAGE = ("I couldn't verify this answer. Two checks gave different results, "
                         "so I'm not showing a number. Reason: ")


def _attempt(name: str, agent: Agent, question: str, brief: str, feedback: str | None,
             sandbox: Sandbox, df: pd.DataFrame) -> Attempt:
    try:
        reply = agent(question, brief, feedback)
    except Exception as exc:  # a broken agent is a failed attempt, never a crash
        return _failed(name, AgentReply(code="", unit="value"), f"Agent error: {type(exc).__name__}: {exc}")
    try:
        if reply.language == "sql":
            run, used = SQLRunner(df).run(reply.code)
            used = sorted(used) if run.ok else []
        else:
            run = sandbox.run(reply.code)
            used = sorted(columns_in_code(reply.code, df.columns)) if run.ok else []
    except Exception as exc:  # pathological code (e.g. parser overflow) is a failed attempt too
        return _failed(name, reply, f"Unsafe code: could not be checked ({type(exc).__name__})")
    return Attempt(agent=name, reply=reply, run=run, columns_in_code=used)


def _failed(name: str, reply: AgentReply, error: str) -> Attempt:
    return Attempt(agent=name, reply=reply, run=RunResult(ok=False, error=error), columns_in_code=[])


def ask(question: str, df: pd.DataFrame, columns: dict[str, ColumnInfo],
        writer: Agent, checker: Agent, max_retries: int = 2) -> Answer:
    brief = build_brief(df, columns)
    facts = dataset_facts(df, columns)
    sandbox = Sandbox(df)
    feedback = None
    rounds: list[tuple[int, str]] = []
    for attempt_number in range(1, max_retries + 2):
        writer_attempt = _attempt("writer", writer, question, brief, feedback, sandbox, df)
        checker_attempt = _attempt("checker", checker, question, brief, feedback, sandbox, df)
        verdict = referee(writer_attempt, checker_attempt, facts)
        if verdict.status == "pass":
            return Answer(status="pass", message="Verified: both checks agree.", answer=verdict.answer,
                          code=writer_attempt.reply.code, attempts=attempt_number)
        if verdict.status == "unclear":
            lines = "\n".join(f"- {meaning}" for meaning in verdict.interpretations)
            return Answer(status="unclear", message=f"{CLARIFY_MESSAGE}\n{lines}", attempts=attempt_number)
        feedback = verdict.feedback
        reason = verdict.reason
        rounds.append((attempt_number, verdict.category))
    return Answer(status="cannot_verify", message=CANNOT_VERIFY_MESSAGE + reason, attempts=max_retries + 1,
                  category=verdict.category, writer=writer_attempt, checker=checker_attempt, rounds=rounds)
