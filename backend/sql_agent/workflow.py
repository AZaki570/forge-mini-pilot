"""The writer's graph: generate, then verify, then execute, then finalize, with retries.

generate asks the model (or compiles the structured form); verify runs the validator and its repairs; execute runs the
SQL; finalize builds the FinalResult. A failure sends the error back to generate, up to MAX_GENERATION_ATTEMPTS; the
same failing SQL twice ends the run instead of spending more calls.
"""
from __future__ import annotations

from contextlib import nullcontext
from typing import Literal

from langgraph.graph import END, START, StateGraph

from .config import MAX_GENERATION_ATTEMPTS, logger
from .pydantic_warm import retry_after_build_race, warm_openai_models
from .prefetched_context import build_generator_user_message
from .result_builder import (
    build_clarification_final_result,
    build_error_final_result,
    build_success_final_result,
)
import inspect
from core import call_budget
from question.understanding import with_understanding
from .state import SQLAgentState
from .tools.database import use_dataset
from .tools.execution import execute_validated_sql
from .validator import strip_sql_comments, validate_sql

warm_openai_models()  # finish the openai response models before two threads can race to build them


def normalise_sql(sql: str | None) -> str:
    """The SQL as one comparable text: parsed and re-rendered (comments and layout gone), lower-cased, spaces collapsed.
    Two attempts that differ only in layout, letter case or comments compare equal."""
    text = (sql or "").strip()
    if not text:
        return ""
    try:
        import sqlglot

        text = sqlglot.parse_one(text, read="duckdb").sql(dialect="duckdb", comments=False)
    except Exception:  # unparseable SQL: compare the raw text
        pass
    return " ".join(text.lower().split())


def _remember_failure(state: SQLAgentState, error: str | None, stage: str | None) -> dict:
    """`failed_sql` with the SQL of this attempt added (as "stage::error"), so an identical retry can be recognised."""
    key = normalise_sql(state.get("sql"))
    failed = dict(state.get("failed_sql") or {})
    if key and error:
        failed.setdefault(key, f"{stage or 'verify'}::{error}")
    return failed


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
            + (f"\nDuckDB says: {execution['detail']}" if execution.get("detail") else "")
        )

    if previous_sql:
        parts.append(f"Previous SQL candidate:\n{previous_sql}")

    if state.get("error"):
        if state.get("identical_retry"):
            parts.append(
                "The previous attempts returned the same SQL, which failed the same way. Change the part the error "
                f"names; do not return the same query again.\nFix this issue:\n{state['error']}"
            )
        else:
            parts.append(f"Fix this issue:\n{state['error']}")

    parts.append(
        "Return a corrected DuckDB SQL candidate using SQLResponse. "
        "Include the full query in the `sql` field. "
        "Use read-only SELECT-style analytics only. "
        "Do not claim the SQL was verified or executed; the workflow handles that."
    )
    return "\n\n".join(parts)


def _plan_takes_feedback(plan) -> bool:
    """Whether the form planner accepts the cross-check feedback as a second argument (older callables take only the question)."""
    try:
        parameters = list(inspect.signature(plan).parameters.values())
    except (TypeError, ValueError):
        return False
    return len(parameters) >= 2 or any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in parameters)


def make_generate_node(generator_agent, understand=None, plan=None, direct=None):
    """Build the generate step. `understand` rewrites the question, `plan` fills and compiles the structured form,
    `direct` asks for the structured reply directly when the agent loop gives up.
    """
    # generate: first attempt tries the structured form (code writes the SQL), then the free writer; retries carry the
    # last error.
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
            # A concept the question is about that nothing in the dictionary mentions: say so instead of letting a
            # model invent a column for it (no model call is spent).
            if attempts == 1 and not feedback:
                from .prefetched_context import missing_concept_message

                missing = missing_concept_message(state["question"])
                if missing:
                    updates["generation_response"] = {
                        "status": "clarification_required", "clarification_question": missing, "error": None,
                        "sql": None, "query": state["question"],
                    }
                    logger.info("GENERATE END | attempt=%s | no column for a concept the question names", attempts)
                    return updates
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

        # A long cohort question that fits the structured form is compiled in code instead of written freely: the
        # model only fills the form, code writes the SQL. Only on the first plain attempt; a retry, a cross-check
        # correction, a follow-up or a patient scope all go to the normal writer, which can adapt.
        # A cross-check correction also asks for the form again, with the value-free feedback: a form that compiled in
        # the first round is better re-read than replaced by free SQL, which loses what the form guarantees (a count of
        # criteria, a fixed grouping). The free writer takes over only when the form is refused.
        if (plan is not None and attempts == 1 and not history and not state.get("scope_note")
                and (not feedback or _plan_takes_feedback(plan))):
            try:
                with _dataset_context(state):
                    compiled = plan(state["question"], feedback) if feedback else plan(state["question"])
            except Exception:  # the form is optional; the normal writer still runs
                logger.exception("SPEC PLAN FAILED | falling back to free SQL")
                compiled = None
            if compiled:
                payload = {
                    "status": "success", "error": None, "clarification_question": None, "query": state["question"],
                    "sql": compiled["sql"], "answer_title": compiled["title"], "explanation": compiled["explanation"],
                    "assumptions": compiled.get("assumptions") or [], "counted_by": compiled["counted_by"],
                    "denominator": compiled.get("denominator"), "key_columns": compiled["key_columns"],
                    "n_column": compiled.get("n_column"),
                    "how_computed": compiled.get("how_computed"),
                }
                updates["generation_response"] = payload
                updates["sql"] = payload["sql"]
                logger.info("GENERATE END | attempt=%s | spec compiled | sql=%s", attempts, payload["sql"])
                return updates

        # A follow-up or a single-patient scope depends on context the reading was not given, so it is skipped there.
        if understand is not None and not history and not state.get("scope_note"):
            # Read the question once (cached), then every attempt carries the same checklist plus its own feedback.
            user_content = with_understanding(user_content, understand(state["question"]))

        response = None
        failure: Exception | None = None
        try:
            response = retry_after_build_race(lambda: generator_agent.invoke(
                {"messages": [{"role": "user", "content": user_content}]}
            ))
        except Exception as exc:
            failure = exc
            if direct is not None and _agent_loop_gave_up(exc):
                # The agent framework asks the model to answer by calling a "structured response" tool and re-asks until a
                # call limit when it does not. A local model at temperature 0 repeats the same reply every time. Asking for
                # the structured reply directly (constrained JSON, no tool loop) is how the planner already works.
                logger.warning("GENERATE | the agent loop gave up (%s); asking for the structured reply directly", type(exc).__name__)
                try:
                    response = {"structured_response": retry_after_build_race(lambda: direct(user_content))}
                except Exception as second:
                    failure = second
        if response is None:
            logger.error("GENERATE FAILED | attempt=%s | %s", attempts, type(failure).__name__, exc_info=failure)
            text = str(failure).lower()
            if isinstance(failure, call_budget.BudgetExceeded):
                safe_error = call_budget.BUDGET_MESSAGE
            elif getattr(failure, "user_message", None):
                # a failure of the AI service itself (rate limited, content filter, timeout ...), in plain words
                safe_error = failure.user_message
            elif _reply_cut_off(text):
                # The reply hit the length cap before the query was complete; say what to change, no content.
                safe_error = ("The model's reply was cut off at the length limit before the query was complete. "
                              "Raise SECUREQUERY_STRUCTURED_MAX_TOKENS (and LLAMA_CPP_MAX_TOKENS for the local model), "
                              "or ask for one measure at a time.")
            elif "context size" in text or "context_length" in text:
                # The prompt plus the reply did not fit the local model's window; say what to change, no content.
                safe_error = ("The model ran out of context space. If you use the local llama.cpp model, restart it "
                              "with a larger --ctx-size (32768 or more), or switch to Azure.")
            else:
                safe_error = f"Model generation failed ({type(failure).__name__})."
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
        updates["identical_retry"] = 0
        updates["grain_accepted"] = False
        earlier = (state.get("failed_sql") or {}).get(normalise_sql(sql)) if attempts > 1 else None
        if earlier is not None and payload.get("status") == "success":
            stage, _, earlier_error = earlier.partition("::")
            if stage == "grain":
                # Only the heuristic grain check objected, and the model stands by its query. Asking again would not
                # change that, so this counts as the last attempt: the query is verified without the heuristic (as on
                # a final attempt) and run, and no further model call is spent.
                updates["grain_accepted"] = True  # skip the heuristic for this SQL; an execution failure can still retry
                logger.info("GENERATE | attempt=%s repeated SQL that only failed the grain check; accepting it", attempts)
            else:
                # The model returned a query that already failed for a reason that cannot change (syntax, schema or
                # execution). Verifying or running it again would only repeat the failure, so remember the error it
                # hit and let the router decide (one stricter retry, then stop).
                updates["identical_retry"] = (state.get("identical_retry") or 0) + 1
                updates["error"] = earlier_error
                logger.info("GENERATE | attempt=%s returned SQL that already failed (repeat %s)", attempts,
                            updates["identical_retry"])
        if payload.get("status") == "success" and (
            not isinstance(sql, str) or not sql.strip()
        ):
            message = "The reply had no SQL; return the full query in the sql field."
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


# Server replies seen in agent.log when the loop could not go on. Each is a fault of the loop (it kept the model's own
# cut-off or oversized conversation), not of the question, so one capped direct call is worth a try.
_LOOP_MESSAGES = (
    "cannot continue an assistant message",   # the reply stopped at the length cap and the loop tried to continue it
    "context size has been exceeded",         # the loop's growing conversation no longer fits the local window
    "speculative batch index",                # a llama.cpp server hiccup on one long request
)
_CUT_OFF_MESSAGES = ("cannot continue an assistant message", "length limit was reached", "finish_reason='length'")


def _agent_loop_gave_up(exc: Exception) -> bool:
    """The generator agent stopped because its tool loop did not produce a structured reply (call limit, bad shape, or
    a server error caused by the loop's own conversation)."""
    if type(exc).__name__ in {"ModelCallLimitExceededError", "StructuredOutputValidationError",
                              "MultipleStructuredOutputsError", "StructuredOutputError"}:
        return True
    text = str(exc).lower()
    return any(marker in text for marker in _LOOP_MESSAGES)


def _reply_cut_off(text: str) -> bool:
    """True when the error says the model's reply stopped at the length cap."""
    return any(marker in text for marker in _CUT_OFF_MESSAGES)


def _grain_problem(state: SQLAgentState, sql: str) -> str | None:
    """A mistake about what a row is (for example averaging a patient attribute over daily rows), found from the
    dictionary levels and the SQL alone, no model and no data. Only used while a retry is still possible, so a
    false alarm can cost a retry but never block an answer."""
    try:
        from llm_checker.agent import analytical_problem
    except ImportError:  # pragma: no cover - the checker package is optional here
        return None
    try:
        with _dataset_context(state):
            return analytical_problem(state.get("question") or "", sql)
    except Exception:  # a heuristic must never break verification
        return None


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
        # Comments are dropped first; the stored and displayed SQL is the stripped one, and that alone is not a repair.
        sql = strip_sql_comments(sql)
        stripped = sql
        # A cohort flag the model computed and never applied is applied here, before anything is checked.
        from .validator.repair import apply_unused_flag, fix_summary_source

        sql = fix_summary_source(sql)  # the writer's own relation: read it when only its columns are needed
        sql = apply_unused_flag(sql, state.get("question"))
        try:
            # A step still at one row per ICU day that later gets counted: collapse it here, no model call needed.
            from llm_checker.agent import apply_daily_step_collapse

            sql, _collapsed = apply_daily_step_collapse(state.get("question") or "", sql)
        except ImportError:  # pragma: no cover - the checker package is part of the same backend
            pass
        validation = validate_sql(sql)
    if validation.get("valid") and (validation.get("sql") or sql) != stripped:
        # Something changed the SQL before it was checked (a cohort flag applied, a column restored): the SQL that
        # runs is the changed one, and every later step (guard, execute, answer record) must see that.
        validation = {**validation, "sql": validation.get("sql") or sql, "repaired": True}
    elif validation.get("valid") and stripped != state.get("sql"):
        validation = {**validation, "sql": stripped}  # only comments went: show the clean text, not a repair
    logger.info(
        "VERIFY | valid=%s | stage=%s",
        validation.get("valid"),
        validation.get("stage"),
    )

    if (validation.get("valid") and state.get("attempts", 0) < MAX_GENERATION_ATTEMPTS
            and not state.get("grain_accepted")):
        problem = _grain_problem(state, validation.get("sql") or sql)  # the SQL that will run, repairs included
        if problem:
            validation = {"valid": False, "stage": "grain", "error": problem}
            logger.info("VERIFY | valid=False | stage=grain")

    updates: dict = {"validation": validation}
    if validation.get("valid") and validation.get("sql") and validation["sql"] != state.get("sql"):
        if validation.get("repaired"):
            logger.info("VERIFY | repaired a step that dropped a column")
        updates["sql"] = validation["sql"]
        # Keep the generation record in step with the SQL that will run, so nothing reads the pre-repair text.
        updates["generation_response"] = {**(state.get("generation_response") or {}), "sql": validation["sql"]}
    if not validation.get("valid"):
        updates["error"] = validation.get("error")
        updates["failed_sql"] = _remember_failure(state, validation.get("error"), validation.get("stage"))
    return updates


def _empty_note(state: SQLAgentState, sql: str) -> str | None:
    """Why nothing came back, when the query has a HAVING rule: run it again without the rule and say how many groups it
    removed. Only counts are reported, and only to the person asking (the note is part of the answer shown to them)."""
    try:
        import sqlglot
        from sqlglot import exp

        tree = sqlglot.parse_one(sql, read="duckdb")
        selects = [s for s in tree.find_all(exp.Select) if s.args.get("having") is not None]
        if not selects:
            return None
        for select in selects:
            select.set("having", None)
        with _dataset_context(state):
            relaxed = execute_validated_sql(tree.sql(dialect="duckdb"))
        groups = relaxed.get("row_count") if relaxed.get("status") == "success" else None
        if not groups:
            return None
        return (f"No group passed the minimum-size rule in the question. {groups} "
                f"{'group matched' if groups == 1 else 'groups matched'} the other conditions, but each had too few "
                "patients to be included.")
    except Exception:  # a note is a courtesy; the empty answer is still correct without it
        return None


def execute_node(state: SQLAgentState) -> dict:
    """Run the verified SQL, keep the SQL that actually ran, and record a failure so a repeat is not verified again.
    """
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
    if execution.get("status") == "success" and execution.get("row_count") == 0:
        note = _empty_note(state, sql)
        if note:
            updates["generation_response"] = {**(state.get("generation_response") or {}), "empty_note": note}
    ran = execution.get("sql")
    if execution.get("status") == "success" and isinstance(ran, str) and ran.strip() and ran != sql:
        # The executor repaired the query again; the answer must show the SQL that actually ran.
        updates["sql"] = ran
    if execution.get("status") != "success":
        updates["error"] = execution.get("error")
        updates["failed_sql"] = _remember_failure(state, execution.get("error"), "execution")
    return updates


def finalize_node(state: SQLAgentState) -> dict:
    """Build the FinalResult from the last state: an answer, a clarification question or an error."""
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
        with _dataset_context(state):  # the explanation reads this dataset's dictionary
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
    """Next step after generate: finalize on a clarification or error, retry when there is no SQL or the same failing SQL
    came back, else verify.
    """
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

    if state.get("identical_retry"):
        # The same failing SQL again. One stricter retry is allowed; a second identical answer ends the run with the
        # error the query hit the first time, with no further verification or model call spent on it.
        if state["identical_retry"] < 2 and _can_retry(state):
            logger.info("RETRY | identical SQL, asking once more with a stricter message")
            return "generate"
        return "finalize"

    return "verify"


def _can_retry(state: SQLAgentState) -> bool:
    return state.get("attempts", 0) < MAX_GENERATION_ATTEMPTS


def route_after_verify(
    state: SQLAgentState,
) -> Literal["execute", "generate", "finalize"]:
    """Next step after verify: execute when valid, retry while attempts remain, else finalize."""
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
    """Next step after execute: finalize on success, retry while attempts remain, else finalize with the error."""
    execution = state.get("execution") or {}
    if execution.get("status") == "success":
        return "finalize"
    if _can_retry(state):
        logger.info("RETRY | after execution")
        return "generate"
    return "finalize"


def build_sql_workflow(generator_agent, understand=None, plan=None, direct=None):
    """Wire the four steps and their routes into a compiled graph."""
    graph = StateGraph(SQLAgentState)

    graph.add_node("generate", make_generate_node(generator_agent, understand, plan, direct))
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
