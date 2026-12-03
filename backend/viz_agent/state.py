"""Structured output schema for the visualization agent (the model's chart choice, validated by pydantic)."""

from pydantic import BaseModel, Field

from sql_agent.state import Presentation


class VisualizationResponse(BaseModel):
    """Structured output of the visualization agent."""

    presentations: list[Presentation] = Field(
        default_factory=list,
        description=(
            "Chart specs, best first. Axis and series keys must be column keys of the "
            "result. Leave empty when no chart would help (use a table instead)."
        ),
    )
    rationale: str | None = Field(
        default=None,
        description="One sentence on why the first chart suits this result.",
    )
