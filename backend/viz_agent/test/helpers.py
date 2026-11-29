"""Shared test helpers for the visualization agent: a fake chart-choosing agent and a builder for FinalResults with a result table."""

from types import SimpleNamespace
from typing import Any

from sql_agent.result_builder import build_success_final_result
from sql_agent.state import Presentation
from viz_agent import visualize_result


class FakeVizAgent:
    """Stands in for the LLM agent: returns the given chart specs, or raises."""

    def __init__(self, specs: list[dict[str, Any]] | None = None, error: Exception | None = None):
        self.specs = specs or []
        self.error = error
        self.messages: list[str] = []

    def invoke(self, payload):
        self.messages.append(payload["messages"][0]["content"])
        if self.error:
            raise self.error
        return {
            "structured_response": SimpleNamespace(
                presentations=[Presentation(**s) for s in self.specs], rationale=None
            )
        }


def sql_result(columns, rows, *, truncated=False, question="q"):
    """What the SQL agent hands over: answer + data, no charts."""
    return build_success_final_result(
        question=question,
        sql="SELECT ...",
        tables_used=["patients"],
        execution={
            "status": "success",
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
        },
        generation={"answer_title": "Title"},
    )


def charted(columns, rows, specs=None, *, agent=None, truncated=False):
    result = sql_result(columns, rows, truncated=truncated)
    agent = agent if agent is not None else FakeVizAgent(specs)
    return visualize_result(agent, result)
