from __future__ import annotations

from contextlib import nullcontext
from typing import Literal

from langgraph.graph import END, START, StateGraph

from .config import MAX_GENERATION_ATTEMPTS, logger
from .prefetched_context import build_generator_user_message
from .result_builder import (
    build_clarification_final_result,
    build_error_final_result,
    build_success_final_result,
)
from .state import SQLAgentState
from .tools.database import use_dataset
from .tools.execution import execute_validated_sql
from .validator import validate_sql


def _clear_pipeline_state() -> dict:
    return {
        "validation": None,
        "execution": None,
        "error": None,
    }


def _dataset_context(state: SQLAgentState):
    dataset = state.get("dataset")
    data_dictionary = state.get("data_dictionary")
    if dataset is None or data_dictionary is None:
        return nullcontext()
    return use_dataset(dataset, data_dictionary)


def _build_regeneration_message(state: SQLAgentState) -> str:
    question = state["question"]
    parts = [
        f"Task type: {state.get('task_type', 'both')}",
        f"Latest user message:\n{question}",
    ]

    validation = state.get("validation")
    execution = state.get("execution")
    previous_sql = state.get("sql")
    if state.get("cross_check_feedback"):
        parts.append(f"An independent check rejected your previous answer: {state['cross_check_feedback']}")

    if validation and not validation.get("valid"):
        parts.append(
            "Deterministic verification failed (syntax, safety, or schema).\n"
            f"Stage: {validation.get('stage')}\n"
            f"Error: {validation.get('error')}"
        )
    elif execution and execution.get("status") != "success":
        parts.append(
            "DuckDB execution failed.\n"
            f"Error: {execution.get('error')}"
        )

    if previous_sql:
        parts.append(f"Previous SQL candidate:\n{previous_sql}")

    if state.get("error"):
        parts.append(f"Fix this issue:\n{state['error']}")

    parts.append(
        "Return a corrected DuckDB SQL candidate using SQLResponse. "
        "Include the full query in the `sql` field. "
        "Use read-only SELECT-style analytics only. "
        "Do not claim the SQL was verified or executed; the workflow handles that."
    )
    return "\n\n".join(parts)


def make_generate_node(generator_agent):
    def generate_node(state: SQLAgentState) -> dict:
        attempts = state.get("attempts", 0) + 1
        logger.info("GENERATE START | attempt=%s", attempts)

        updates = {
            **_clear_pipeline_state(),
            "attempts": attempts,
        }

        with _dataset_context(state):
            history = state.get("conversation_history") or []
            feedback = state.get("cross_check_feedback")
            if attempts == 1 and feedback:
                user_content = build_generator_user_message(
                    question=state["question"],
                    task_type=state.get("task_type", "both"),
                    conversation_history=history,
                    scope_note=state.get("scope_note"),
                    retry_body=(
                        f"User question:\n{state['question']}\n\n"
                        f"An independent check rejected your previous answer: {feedback}"
                    ),
                )
            elif attempts == 1:
                user_content = build_generator_user_message(
                    question=state["question"],
                    task_type=state.get("task_type", "both"),
                    conversation_history=history,
                    scope_note=state.get("scope_note"),
                )
            else:
                user_content = build_generator_user_message(
                    question=state["question"],
                    task_type=state.get("task_type", "both"),
                    conversation_history=history,
                    scope_note=state.get("scope_note"),
                    retry_body=_build_regeneration_message(state),
                )

        try:
            response = generator_agent.invoke(
                {"messages": [{"role": "user", "content": user_content}]}
            )
        except Exception as exc:
            logger.exception("GENERATE FAILED | attempt=%s", attempts)
            safe_error = f"Model generation failed ({type(exc).__name__})."
            updates["generation_response"] = {
                "status": "error",
                "error": safe_error,
            }
            updates["error"] = safe_error
            return updates

        structured = response.get("structured_response")
        if structured is None:
            updates["generation_response"] = {
                "status": "error",
                "error": "Generator did not return structured output.",
            }
            updates["error"] = updates["generation_response"]["error"]
            return updates

        if hasattr(structured, "model_dump"):
            payload = structured.model_dump()
        else:
            payload = dict(structured)

        payload["query"] = state["question"]
        updates["generation_response"] = payload
        updates["sql"] = payload.get("sql")

        sql = updates["sql"]
        if payload.get("status") == "success" and (
            not isinstance(sql, str) or not sql.strip()
        ):
            message = (
                "Generator returned status=success without a non-empty `sql` field. "
                "Return the complete DuckDB query in `sql`."
            )
            updates["error"] = message
            logger.warning("GENERATE | %s", message)

        logger.info(
            "GENERATE END | attempt=%s | status=%s | sql=%s",
            attempts,
            payload.get("status"),
            payload.get("sql"),
        )
        return updates

    return generate_node


def verify_node(state: SQLAgentState) -> dict:
    """Deterministic SQL verification: syntax, safety, and schema references."""

    sql = state.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        validation = {
            "valid": False,
            "stage": "generation",
            "error": "Missing SQL to verify.",
        }
        logger.info("VERIFY | valid=False | stage=generation")
        return {"validation": validation, "error": validation["error"]}

    with _dataset_context(state):
        validation = validate_sql(sql)
    logger.info(
        "VERIFY | valid=%s | stage=%s",
        validation.get("valid"),
        validation.get("stage"),
    )

    updates: dict = {"validation": validation}
    if not validation.get("valid"):
        updates["error"] = validation.get("error")
    return updates


def execute_node(state: SQLAgentState) -> dict:
    sql = state["sql"]
    assert isinstance(sql, str)

    logger.info("EXECUTE START")
    with _dataset_context(state):
        execution = execute_validated_sql(sql)
    logger.info(
        "EXECUTE END | status=%s | row_count=%s",
        execution.get("status"),
        execution.get("row_count"),
    )

    updates: dict = {"execution": execution}
    if execution.get("status") != "success":
        updates["error"] = execution.get("error")
    return updates


def finalize_node(state: SQLAgentState) -> dict:
    gen = state.get("generation_response") or {}
    question = state["question"]

    if gen.get("status") == "clarification_required":
        final = build_clarification_final_result(
            question=question,
            clarification_question=str(
                gen.get("clarification_question") or "Clarification required."
            ),
            generation=gen,
            task_type=state.get("task_type", "both"),
        )
        logger.info("FINALIZE | clarification_required")
        return {
            "final_response": final,
            "status": "clarification_required",
        }

    validation = state.get("validation") or {}
    execution = state.get("execution") or {}

    if validation.get("valid") and execution.get("status") == "success":
        tables_used = validation.get("tables_used") or gen.get("tables_used") or []
        final = build_success_final_result(
            question=question,
            sql=state.get("sql"),
            tables_used=list(tables_used),
            execution=execution,
            generation=gen,
            task_type=state.get("task_type", "both"),
        )
        logger.info("FINALIZE | success")
        return {
            "final_response": final,
            "status": "success",
            "execution_results": execution,
        }

    error = (
        state.get("error")
        or validation.get("error")
        or execution.get("error")
        or gen.get("error")
        or "SQL workflow failed."
    )

    final = build_error_final_result(
        question=question,
        error=error,
        sql=state.get("sql"),
        generation=gen,
        task_type=state.get("task_type", "both"),
    )
    logger.info("FINALIZE | error | %s", error)
    return {
        "final_response": final,
        "status": "error",
    }


def route_after_generate(
    state: SQLAgentState,
) -> Literal["verify", "generate", "finalize"]:
    gen = state.get("generation_response") or {}
    status = gen.get("status")

    if status == "clarification_required":
        return "finalize"

    if status == "error":
        return "finalize"

    sql = state.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        if _can_retry(state):
            logger.info("RETRY | after generation missing sql")
            return "generate"
        return "finalize"

    return "verify"


def _can_retry(state: SQLAgentState) -> bool:
    return state.get("attempts", 0) < MAX_GENERATION_ATTEMPTS


def route_after_verify(
    state: SQLAgentState,
) -> Literal["execute", "generate", "finalize"]:
    validation = state.get("validation") or {}
    if validation.get("valid"):
        return "execute"
    if _can_retry(state):
        logger.info("RETRY | after deterministic verification")
        return "generate"
    return "finalize"


def route_after_execute(
    state: SQLAgentState,
) -> Literal["finalize", "generate"]:
    execution = state.get("execution") or {}
    if execution.get("status") == "success":
        return "finalize"
    if _can_retry(state):
        logger.info("RETRY | after execution")
        return "generate"
    return "finalize"


def build_sql_workflow(generator_agent):
    graph = StateGraph(SQLAgentState)

    graph.add_node("generate", make_generate_node(generator_agent))
    graph.add_node("verify", verify_node)
    graph.add_node("execute", execute_node)
    graph.add_node("finalize", finalize_node)

    graph.add_edge(START, "generate")
    graph.add_conditional_edges(
        "generate",
        route_after_generate,
        {"verify": "verify", "generate": "generate", "finalize": "finalize"},
    )
    graph.add_conditional_edges(
        "verify",
        route_after_verify,
        {"execute": "execute", "generate": "generate", "finalize": "finalize"},
    )
    graph.add_conditional_edges(
        "execute",
        route_after_execute,
        {"finalize": "finalize", "generate": "generate"},
    )
    graph.add_edge("finalize", END)

    return graph.compile()
