"""Visualization agent: turns a verified SQL result into chart specs.

It runs after the SQL workflow has succeeded, outside its generate/verify/execute loop,
so a poor chart can never trigger SQL regeneration. The model sees a data-free profile;
its proposals are validated against the real rows, and a deterministic inference path
takes over whenever the model is unavailable or returns nothing usable.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware

from sql_agent.agent import create_chat_model
from sql_agent.config import logger
from sql_agent.state import FinalResult, Presentation

from .profile import build_profile, is_simple_shape, is_small_summary
from .usefulness import chart_carries_information, has_chartable_numbers
from .state import VisualizationResponse
from .codegen import build_scripts
from .validate import CHART_PRESENTATION_TYPES, build_presentations, fill_charts, requested_chart_kinds, widen_to_long

PROMPT_PATH = Path(__file__).parent / "prompts" / "viz_agent.md"
VIZ_MODEL_CALL_LIMIT = 2  # one proposal and one retry of a malformed reply; a chart is optional
MAX_CHARTS = 4  # every table answer comes with this many different charts (see validate.fill_charts)


@lru_cache(maxsize=1)
def _system_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


def create_visualization_agent(model=None, model_provider: str | None = None):
    """Structured-output agent with no tools. Uses its own model instance (own rate limiter)."""
    model = model or create_chat_model(model_provider, shared=False)
    return create_agent(
        model=model,
        tools=[],
        system_prompt=_system_prompt(),
        response_format=VisualizationResponse,
        middleware=[
            ModelCallLimitMiddleware(run_limit=VIZ_MODEL_CALL_LIMIT, exit_behavior="error"),
        ],
    )


def _user_message(result: FinalResult) -> str:
    assert result.data is not None
    answer = result.answer
    payload = {
        "question": result.question,
        "answer_title": answer.title if answer else None,
        "answer_summary": answer.summary if answer else None,
        "sql": result.metadata.sql if result.metadata else None,
        "result_profile": build_profile(result.data),
    }
    return "Choose charts for this verified SQL result.\n\n" + json.dumps(
        payload, ensure_ascii=False, default=str
    )


def _propose(agent, result: FinalResult) -> list[dict] | None:
    """Ask the model for chart specs. ``None`` means no usable answer (failure)."""
    try:
        response = agent.invoke(
            {"messages": [{"role": "user", "content": _user_message(result)}]}
        )
    except Exception as exc:
        logger.warning("VIZ MODEL FAILED | %s", type(exc).__name__)
        return None
    structured = response.get("structured_response")
    if structured is None:
        return None
    items = structured.presentations if hasattr(structured, "presentations") else []
    logger.info("VIZ PROPOSED | %s", [getattr(p, "type", None) for p in items])
    return [p.model_dump() if hasattr(p, "model_dump") else dict(p) for p in items]


def visualize_result(
    agent,
    result: FinalResult,
    *,
    cohort_file: str | None = None,
    fix_steps: list[dict] | None = None,
    with_code: bool = True,
    code_on_demand: bool = False,
) -> FinalResult:
    """Attach chart presentations to a successful SQL result. Never changes anything else."""
    if result.status != "success" or result.data is None or result.answer is None:
        return result
    # Single-value answers render as a metric; there is nothing to chart.
    if result.answer.type != "table":
        return result

    data = result.data
    title = result.answer.title
    # One row with a column per measure would chart as several single bars: chart it as one row per measure instead.
    answer_table = data  # the shape the table has as the answer, before any reshape for the charts
    widened = widen_to_long(data)
    reshape: list[str] = []
    if widened is not None:
        data, reshape = widened
        result = result.model_copy(update={"chart_data": data})
    if data.truncated:
        candidates: list[dict] | None = []  # partial rows cannot support trustworthy charts
    elif not has_chartable_numbers(data):
        candidates = []  # one bar, two points, 0 0 0: nothing a chart would add, so the model is not even asked
    elif agent is None:
        candidates = None
    elif (is_simple_shape(answer_table) or is_small_summary(answer_table)) and os.getenv("SECUREQUERY_VIZ_MODEL", "always").strip().lower() == "auto":
        # Opt-in (SECUREQUERY_VIZ_MODEL=auto): for one label column and one number column, or a few groups with many
        # measures, the rule-based chart is enough and this skips a model call. By default every table result is offered
        # up to three different views.
        candidates = None
    else:
        candidates = _propose(agent, result.model_copy(update={"data": data}))
    if candidates is not None:
        candidates = candidates[:MAX_CHARTS]
    presentations = build_presentations(data=data, candidates=candidates, title=title)
    # Whatever was proposed (by the model or inferred from the data), a chart that only repeats the table is dropped.
    presentations = [p for p in presentations if p.type not in CHART_PRESENTATION_TYPES or chart_carries_information(data, p)]
    presentations = fill_charts(data=data, presentations=presentations, title=title, target=MAX_CHARTS, question=result.question)
    if not any(p.type in CHART_PRESENTATION_TYPES for p in presentations):
        presentations = build_presentations(data=data, candidates=[], title=title)  # the table presentation
    sql = result.metadata.sql if result.metadata else None

    def attach_code(p: Presentation) -> Presentation:
        if not with_code:
            return p
        if code_on_demand and not reshape:  # a reshaped chart's script needs the reshape lines, so it is built now
            # The scripts are large and most answers never open the Python tab, so they are built on request.
            return p.model_copy(update={"code_on_demand": True})
        scripts = build_scripts(p, data, sql=sql, cohort_file=cohort_file, fix_steps=fix_steps, after_load=reshape)
        return p.model_copy(
            update={"python_code": scripts["plotly"], "python_code_seaborn": scripts["seaborn"]}
        )

    charts = [attach_code(p) for p in presentations if p.type in CHART_PRESENTATION_TYPES]
    primary: Presentation | None = (
        charts[0] if charts else (presentations[0] if presentations else result.presentation)
    )
    logger.info("VIZ RESULT | charts=%s", [p.type for p in charts])
    # The question named the graph and only that graph was made (the app then adds no other kinds as alternatives).
    named = requested_chart_kinds(result.question)
    only_named = bool(named and charts and all(p.type in named for p in charts))
    return result.model_copy(update={"presentation": primary, "presentations": charts, "chart_requested": only_named})
