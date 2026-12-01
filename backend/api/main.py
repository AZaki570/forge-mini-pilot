"""FastAPI adapter between SecureQuery and the existing SQL agent."""
from __future__ import annotations

import base64
import csv
import inspect
import json
import os
import re
import queue
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any, Literal

import duckdb
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from sql_agent.agent import (
    ask_agent,
    create_chat_model,
    create_sql_workflow,
    get_active_model_provider,
    get_model_selection_status,
    probe_structured_model,
    set_active_model_provider,
)
from core import answer_store, call_budget
from sql_agent import examples
from sql_agent.config import logger, new_request_tag, request_tag, use_request_tag
from sql_agent.result_builder import build_error_final_result
from sql_agent.state import CrossCheck, FinalResult, HowComputed, QueryMetadata, Reused
from sql_agent.tools.database import TABLE_NAME
from core.dataset_roles import roles_for
from core.dictionary_import import match_columns, stated_level, stated_type, unstated_notes
from sql_agent.tools.execution import MAX_RESULT_ROWS, run_sandbox_sql
from py_sandbox.runner import PythonBusy, python_sandbox_enabled, run_python, sandbox_info
from viz_agent import create_visualization_agent, visualize_result
from viz_agent.runner import RenderError, chart_scripts, render_chart_png, warm_up
from forge.agents import make_checker
from verification.checker_llm import checker_llm
from verification import demo
from verification.cross_check import cross_check
from verification.forge_engine import forge_enabled, run_forge_pipeline
from verification.llm_checker_side import make_llm_sql_checker
from verification.settings import checker_kind, cross_check_enabled, cross_check_rounds
from verification.question_log import log_question
from verification.weekly_summary import QUESTION_LOG

from forge.prep import (
    SENTINELS,
    ColumnInfo,
    NUMERIC_TYPES,
    apply_fixes,
    find_issues,
    parse_dictionary,
)

def _max_csv_length() -> int:
    """Largest cohort/dictionary upload in characters. SECUREQUERY_MAX_CSV_MB overrides the default."""
    try:
        mb = float(os.environ.get("SECUREQUERY_MAX_CSV_MB", "300"))
    except ValueError:
        mb = 300.0
    return int(max(mb, 1) * 1_000_000)


MAX_CSV_LENGTH = _max_csv_length()
DATASET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# roles whose absence is worth telling the person about at import (the rest are reported on request)
_CORE_ROLES = ("entity", "day", "outcome_death")


# Layout of this file:
#   - request and response models (what the web app sends and gets back)
#   - dataset mounting: parse the CSVs, find issues, apply fixes, build the data dictionary frame
#   - the question pipeline: _run_sql_agent (call budget, log tag) > _run_sql_agent_inner (route, split, cross-check,
#     relax the minimum-size rule) > _query / _query_stream (charts, answer store, response)
#   - small routes: health, model selection, connection test, schema, feedback, data-team reports
#   - the sandboxes: SQL, Python and chart code
class MountRequest(BaseModel):
    """Upload of a dataset: the cohort CSV, its data dictionary CSV, and the fixes the user accepted after the import
    check.
    """
    dataset_id: str = Field(min_length=1, max_length=128)
    cohort_file_name: str = Field(default="cohort.csv", max_length=255)
    dictionary_file_name: str = Field(default="dictionary.csv", max_length=255)
    cohort_csv: str = Field(min_length=1, max_length=MAX_CSV_LENGTH)
    dictionary_csv: str = Field(min_length=1, max_length=MAX_CSV_LENGTH)
    confirm_issues: bool = False
    accepted_issue_ids: list[str] = Field(default_factory=list, max_length=1_000)


class ConversationTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8_000)


class QueryScope(BaseModel):
    """Restrict a query to one patient: the server filters the frame, the model never sees the ID."""

    column: str = Field(min_length=1, max_length=128)
    id: str = Field(min_length=1, max_length=256)


class QueryRequest(BaseModel):
    """A question about a mounted dataset, with optional patient scope, prior turns for follow-ups, and `fresh` to skip a
    stored answer.
    """
    dataset_id: str = Field(min_length=1, max_length=128)
    scope: QueryScope | None = None
    question: str = Field(min_length=1, max_length=4_000)
    conversation_history: list[ConversationTurn] = Field(
        default_factory=list,
        max_length=24,
        description="Prior turns so follow-ups (e.g. revised bins) keep context.",
    )
    fresh: bool = Field(default=False, description="Skip the stored verified answer and compute again.")


class ModelSelectionRequest(BaseModel):
    provider: Literal["azure", "llama_cpp"]


class PrepIssuePayload(BaseModel):
    """One problem found while importing the data (and its suggested fix), shown to the user for confirmation."""
    id: str
    column: str
    question: str
    action: Literal["set_missing", "rename"]
    detail: dict[str, Any]


class MountResponse(BaseModel):
    """The result of mounting: row and column counts, the import issues and fixes, and notes on what the dictionary
    leaves unsaid.
    """
    dataset_id: str
    table_name: str
    row_count: int
    column_count: int
    confirmation_required: bool = False
    issues: list[PrepIssuePayload] = Field(default_factory=list)
    applied_issue_ids: list[str] = Field(default_factory=list)
    dictionary_notes: list[str] = Field(default_factory=list)


class QueryResponse(BaseModel):
    """The answer to a question (a FinalResult), with the result cross-checked and charts attached."""
    result: FinalResult
    # Echo of the scope the server actually applied, so a client can detect an older server that ignored it.
    scope: "QueryScope | None" = None


class SandboxRunRequest(BaseModel):
    """A read-only SQL statement to run against a mounted dataset."""
    dataset_id: str = Field(min_length=1, max_length=128)
    sql: str = Field(min_length=1, max_length=20_000)
    max_rows: int = Field(default=MAX_RESULT_ROWS, ge=1, le=MAX_RESULT_ROWS)


class SandboxRunResponse(BaseModel):
    """Result of a sandbox SQL run: columns and rows (capped), row count and whether it was cut off."""
    status: Literal["success", "error"]
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    elapsed_ms: int = 0
    stage: str | None = None
    error: str | None = None
    sql: str | None = None  # the repaired SQL that actually ran, when it differs from what was sent


class PythonRunRequest(BaseModel):
    """Python code for the sandbox (see py_sandbox/ for what it may import and do)."""
    dataset_id: str = Field(min_length=1, max_length=128)
    # The real size limit is enforced by the validator (20 KB); this only bounds what is parsed.
    code: str = Field(min_length=1, max_length=40_000)


class PythonRunResponse(BaseModel):
    """Result of a Python sandbox run: printed output, a capped result table, an optional chart image, or the error and its line."""
    status: Literal["success", "error"]
    stage: str | None = None
    error: str | None = None
    line: int | None = None
    stdout: str = ""
    stdout_truncated: bool = False
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    total_rows: int = 0
    truncated: bool = False
    columns_truncated: bool = False
    image: str | None = None
    image_error: str | None = None
    elapsed_ms: int = 0


class PythonInfoLimits(BaseModel):
    """The sandbox's limits (time, memory, output size)."""
    timeout_seconds: float
    max_source_bytes: int
    max_rows: int
    max_columns: int
    stdout_bytes: int
    max_image_bytes: int
    max_sql_calls: int


class PythonInfoResponse(BaseModel):
    """Whether the Python sandbox is on, its limits and its allowed modules."""
    enabled: bool
    allowed_modules: list[str]
    provided_names: list[str]
    limits: PythonInfoLimits


class VizRunRequest(BaseModel):
    """A SQL query and chart settings to draw as a picture with plotly or seaborn."""
    dataset_id: str = Field(min_length=1, max_length=128)
    library: Literal["plotly", "seaborn"]
    sql: str = Field(min_length=1, max_length=20_000)
    presentation: dict[str, Any]


class VizCodeRequest(BaseModel):
    """A SQL query and chart settings; the reply is the Python chart code for them."""
    dataset_id: str = Field(min_length=1, max_length=128)
    sql: str = Field(min_length=1, max_length=20_000)
    presentation: dict[str, Any]


class VizCodeResponse(BaseModel):
    python_code: str | None = None
    python_code_seaborn: str | None = None


class VizRunResponse(BaseModel):
    image_base64: str
    media_type: Literal["image/png"] = "image/png"


class SchemaColumn(BaseModel):
    """One column of the mounted table: its name and database type."""
    name: str
    type: str
    description: str | None = None


class SchemaResponse(BaseModel):
    """The table name, row count and columns of a mounted dataset."""
    dataset_id: str
    table_name: str
    row_count: int
    columns: list[SchemaColumn]


@dataclass
class MountedDataset:
    """A dataset held in memory for the session: data, the dictionary, per-column info, the import fixes and a
    fingerprint that keys stored answers.
    """
    frame: pd.DataFrame
    dictionary: pd.DataFrame
    columns: dict[str, ColumnInfo]
    cohort_file_name: str = "cohort.csv"
    fix_steps: list[dict[str, Any]] = field(default_factory=list)
    # what the dictionary does not say (levels, descriptions, roles); shown in the import confirmation
    dictionary_notes: list[str] = field(default_factory=list)
    # a hash of the data and dictionary in use; keys the verified answer store ('' = nothing is stored)
    fingerprint: str = ""


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    # Build the chart renderer's font cache in the background so the first Run is fast.
    threading.Thread(target=warm_up, daemon=True).start()
    yield


app = FastAPI(title="SecureQuery SQL Agent API", version="0.1.0", lifespan=_lifespan)
_datasets: dict[str, MountedDataset] = {}

_datasets_lock = threading.RLock()


def _issue_payload(issue) -> PrepIssuePayload:
    detail = dict(issue.detail)
    if "outside" in detail:
        detail["sentinels"] = list(SENTINELS)
    return PrepIssuePayload(
        id=issue.id,
        column=issue.column,
        question=issue.question,
        action=issue.action,
        detail=detail,
    )


def _csv_header(text: str) -> list[str]:
    try:
        header = next(csv.reader(StringIO(text)))
    except (csv.Error, StopIteration) as exc:
        raise ValueError("CSV must include a header row") from exc
    names = [value.strip().lstrip("\ufeff") for value in header]
    folded = [name.casefold() for name in names]
    if not names or any(not name for name in names) or len(set(folded)) != len(folded):
        raise ValueError("CSV columns must have unique, non-empty names")
    return names


def _read_cohort(text: str) -> pd.DataFrame:
    names = _csv_header(text)
    try:
        frame = pd.read_csv(StringIO(text))
    except (pd.errors.ParserError, ValueError, UnicodeError) as exc:
        raise ValueError("Cohort CSV could not be parsed") from exc
    frame.columns = names
    if frame.empty:
        raise ValueError("Cohort CSV must include at least one data row")
    return frame


def _normalized_header(value: str) -> str:
    return re.sub(r"\s+", "_", value.strip().lower())


def _dictionary_frame(text: str, cohort: pd.DataFrame) -> pd.DataFrame:
    return _dictionary_with_notes(text, cohort)[0]


def _dictionary_with_notes(text: str, cohort: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """The dictionary in the canonical shape (variable, level, type, units_or_values, description) plus notes on what it does
    not say. The web app chooses the variable-name column and the dictionary columns, so the backend always receives the
    canonical headers; this only translates the dictionary's own words (level words, type words) into the vocabulary the
    guards compare, matches names to data columns ignoring case and punctuation, and NEVER infers meaning from the data."""
    _csv_header(text)
    try:
        source = pd.read_csv(StringIO(text), dtype=str, keep_default_na=False)
    except (pd.errors.ParserError, ValueError, UnicodeError) as exc:
        raise ValueError("Dictionary CSV could not be parsed") from exc
    normalized_columns = [_normalized_header(str(name)) for name in source.columns]
    if len(set(normalized_columns)) != len(normalized_columns):
        raise ValueError("Dictionary columns must be unique after normalization")
    source.columns = normalized_columns
    if "variable" not in source.columns:
        raise ValueError('Dictionary CSV must include a "variable" column')

    notes: list[str] = []
    named = [str(row.get("variable", "")).strip() for row in source.to_dict(orient="records")]
    matched = match_columns([name for name in named if name], list(cohort.columns))
    renamed = [f"{name} -> {column}" for name, column in matched.items() if column and column != name]
    if renamed:
        notes.append(f"{len(renamed)} dictionary name(s) were matched to data columns ignoring case and punctuation ({', '.join(renamed[:4])}).")
    storage_typed = 0
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for source_row in source.to_dict(orient="records"):
        listed = str(source_row.get("variable", "")).strip()
        if not listed:
            continue
        variable = matched.get(listed) or listed
        if variable.casefold() in seen:
            raise ValueError("Dictionary variable names must be unique")
        seen.add(variable.casefold())

        description = str(source_row.get("description", "")).strip()
        source_type = str(source_row.get("type") or source_row.get("kind") or "").strip().lower()
        # what the dictionary says (its own type word, or a labelled "Type: ..." part of a composed description)
        data_type = stated_type(source_type, description)
        if data_type is None:
            # no usable type in the dictionary: the storage type of the column is all there is (a fact about storage)
            storage_typed += 1
            if variable in cohort and pd.api.types.is_numeric_dtype(cohort[variable]):
                data_type = "numeric"
            else:
                data_type = "categorical"

        units = str(source_row.get("units_or_values", "")).strip()
        if units in {"—", "-", "unspecified"}:
            units = ""
        if not units and data_type in NUMERIC_TYPES:
            unit = str(source_row.get("unit", "")).strip()
            reference_range = str(source_row.get("reference_range", "")).strip()
            units = " ".join(
                part for part in (unit, reference_range)
                if part and part not in {"—", "-", "unspecified"}
            )
        if not units and data_type == "categorical":
            data_type = "string"
        units = units.replace("–", "-").replace("—", "-")

        if not description:
            description = str(source_row.get("label", variable)).strip()
            extra = [source_row.get("collection_method", ""), source_row.get("validation_rule", "")]
            description = ". ".join(
                [description, *(str(item).strip() for item in extra if str(item).strip())]
            )

        rows.append({
            "variable": variable,
            # the level the dictionary states, in the code's words; a level it does not state stays "Unspecified" (unknown)
            "level": stated_level(source_row.get("level", ""), description) or "Unspecified",
            "type": data_type,
            "units_or_values": units,
            "description": description,
        })

    if not rows:
        raise ValueError("Dictionary CSV must include at least one variable row")
    if storage_typed:
        notes.append(f"{storage_typed} dictionary row(s) state no usable type, so the storage type of the column was used.")
    known = {row["variable"].casefold() for row in rows}
    for name in cohort.columns:
        if name.casefold() in known:
            continue
        rows.append({
            "variable": name,
            "level": "Unspecified",
            "type": "numeric" if pd.api.types.is_numeric_dtype(cohort[name]) else "string",
            "units_or_values": "",
            "description": "No data dictionary entry was supplied.",
        })
    dictionary = pd.DataFrame(rows)
    notes += unstated_notes(dictionary, list(cohort.columns))
    return dictionary, notes


def _parse_dataset(request: MountRequest) -> MountedDataset:
    if not DATASET_ID.fullmatch(request.dataset_id):
        raise ValueError("dataset_id contains unsupported characters")
    cohort = _read_cohort(request.cohort_csv)
    dictionary, notes = _dictionary_with_notes(request.dictionary_csv, cohort)
    notes += roles_for(cohort, dictionary).note_lines(_CORE_ROLES)
    return MountedDataset(
        cohort, dictionary, parse_dictionary(dictionary), cohort_file_name=request.cohort_file_name,
        dictionary_notes=notes,
    )


def _find_dataset(request: QueryRequest | SandboxRunRequest | PythonRunRequest | VizRunRequest | VizCodeRequest | str) -> MountedDataset:
    dataset_id = request if isinstance(request, str) else request.dataset_id
    if not DATASET_ID.fullmatch(dataset_id):
        raise HTTPException(status_code=422, detail="dataset_id contains unsupported characters")
    with _datasets_lock:
        mounted = _datasets.get(dataset_id)
    if mounted is None:
        raise HTTPException(status_code=404, detail="Dataset is not mounted; upload it again and retry")
    return mounted


SCOPE_NOTE = (
    "The table holds the rows of one patient only; the application has already restricted it. "
    "Answer about this single patient. Do not filter on or group by the patient identifier, and "
    "do not compute cohort-level statistics."
)


def _id_text(column: pd.Series) -> pd.Series:
    """IDs as text, so 12 matches a column pandas read as 12.0 (a float because of blanks)."""
    if pd.api.types.is_float_dtype(column):
        whole = column.notna() & (column % 1 == 0)
        text = column.astype(str)
        text[whole] = column[whole].astype("int64").astype(str)
        return text.str.strip()
    return column.astype(str).str.strip()


def _scoped(mounted: MountedDataset, scope: QueryScope | None) -> MountedDataset:
    """The dataset as the agent should see it: unchanged, or reduced to one patient's rows."""
    if scope is None:
        return mounted
    if scope.column not in mounted.frame.columns:
        raise HTTPException(status_code=422, detail="Unknown patient ID column")
    rows = mounted.frame[_id_text(mounted.frame[scope.column]) == scope.id.strip()]
    if rows.empty:
        raise HTTPException(status_code=404, detail="No patient with that ID")
    return MountedDataset(
        rows.reset_index(drop=True),
        mounted.dictionary,
        mounted.columns,
        cohort_file_name=mounted.cohort_file_name,
        fix_steps=mounted.fix_steps,
    )


def _checked_result(request: QueryRequest, mounted: MountedDataset, run_sql_agent, checker, *,
                    demo_mode: bool = False, conversation_history: list[dict[str, str]] | None = None,
                    scope_note: str | None = None, on_status=None) -> FinalResult:
    """Runs the independent cross-check, then records the outcome. Shared by real and demo mode."""
    task_type = "both"
    try:
        # Every answer is checked by an independent second method before it is shown.
        result = cross_check(
            request.question,
            frame=mounted.frame,
            dictionary=mounted.dictionary,
            run_sql_agent=run_sql_agent,
            checker=checker,
            conversation_history=conversation_history,
            scope_note=scope_note,
            max_rounds=cross_check_rounds(),
            **({"on_status": on_status} if on_status else {}),
        )
    except Exception as exc:
        return build_error_final_result(
            question=request.question,
            error=f"The request could not be completed ({type(exc).__name__}).",
            task_type=task_type,
        )
    if demo_mode and result.metadata:
        result.metadata.assumptions = [*result.metadata.assumptions, demo.DEMO_NOTE]
    cross = result.metadata.cross_check if result.metadata else None
    _record_check_in_explanation(result)
    if cross and cross.status == "agreed" and result.metadata.sql:
        result.metadata.answer_id = _remember_checked_answer(
            request.question, result.metadata.sql, mounted.frame.columns
        )
    try:
        log_question(QUESTION_LOG, dataset_id=request.dataset_id, question=request.question, result=result)
    except Exception:  # the history is useful, but never worth losing an answer over
        logger.warning("QUESTION LOG FAILED")
    return result


def _record_check_in_explanation(result: FinalResult) -> None:
    """Say in `how_computed` how the answer was checked; an answer that did not pass its check has no explanation."""
    from question.answer_explanation import with_checked_by

    metadata = result.metadata
    if metadata is None or metadata.how_computed is None:
        return
    try:
        how = with_checked_by(metadata.how_computed.model_dump(), metadata.cross_check)
        metadata.how_computed = HowComputed(**how) if how else None
    except Exception:  # noqa: BLE001 - an explanation is never worth losing an answer over
        logger.warning("EXPLANATION CHECK NOTE FAILED")
        metadata.how_computed = None


def _unchecked_result(request: QueryRequest, run_sql_agent) -> FinalResult:
    """Cross-check switched off (SECUREQUERY_CROSS_CHECK=off): the SQL agent's answer, labelled as not cross-checked."""
    task_type = "both"
    try:
        result = run_sql_agent(None)
    except Exception as exc:
        return build_error_final_result(
            question=request.question,
            error=f"The request could not be completed ({type(exc).__name__}).",
            task_type=task_type,
        )
    if result.metadata is None:
        result.metadata = QueryMetadata()
    result.metadata.cross_check = CrossCheck(
        status="not_checked",
        category="switched_off",
        reason="Cross-checking is switched off on this server, so this answer was not checked by a second method.",
    )
    _record_check_in_explanation(result)
    try:
        log_question(QUESTION_LOG, dataset_id=request.dataset_id, question=request.question, result=result)
    except Exception:
        logger.warning("QUESTION LOG FAILED")
    return result


def _general_model_call(model_provider: str):
    """A (system, user) -> text call on the selected model, for answers that are not SQL."""
    def call(system: str, user: str) -> str:
        reply = create_chat_model(model_provider).invoke([("system", system), ("user", user)])
        return str(getattr(reply, "content", reply) or "")

    return call


def _general_answer_if_not_a_data_question(request: QueryRequest, mounted: MountedDataset, model_provider: str,
                                           on_status=None) -> FinalResult | None:
    """A question that is not about the data ("explain that SQL", "what does SOFA mean") is answered by the model from the
    dictionary and the conversation, without SQL, and labelled as not checked. None means: run the normal pipeline."""
    from question.general_answer import (answer_general, answer_general_part, classify_with_model, dictionary_text,
                                         general_result, route_question)
    from core.shared_context import format_conversation

    try:
        history = [t.model_dump() for t in request.conversation_history]
        call = _general_model_call(model_provider)
        decision = route_question(request.question, bool(history))
        if decision == "ask":
            decision = classify_with_model(request.question, call)
        if decision == "both":
            # A data part and a part that needs no data ("if X is true, then explain Y"): the pipeline answers the data
            # part; the no-data part is written now and added to the verified answer afterwards.
            part = answer_general_part(request.question, format_conversation(history), dictionary_text(mounted.dictionary), call)
            if part:
                call_budget.memo()["general_part"] = part
            return None
        if decision != "general":
            return None
        if on_status:
            on_status("This is not a data question. Answering it directly, without running SQL…")
        text = answer_general(request.question, format_conversation(history), dictionary_text(mounted.dictionary, limit=12_000), call)
        return general_result(request.question, text) if text else None
    except Exception:  # never worth losing a data answer over: the normal pipeline runs instead
        logger.exception("GENERAL ANSWER FAILED | using the data pipeline")
        return None


def _with_minimum_rule_left_out(request: QueryRequest, result: FinalResult, retry) -> FinalResult:
    """When the question's "only include groups with at least N patients" rule leaves nothing to show (the answer
    came back verified but empty: no group reaches the minimum on this data), ask the question again without that rule
    and say so. The second answer goes through the same two-method check, so what is shown is still verified.

    Only an EMPTY answer triggers this. A query that could not run, a failed check or a disagreement says nothing about
    the minimum, so asking again without it would only spend a second round of model calls on the same failure."""
    from question.relax import drop_minimum_size_rule, relaxed_note

    empty = result.status == "success" and result.data is not None and result.data.row_count == 0
    split = drop_minimum_size_rule(request.question) if empty else None
    if split is None:
        return result
    relaxed_question, clause = split
    try:
        second = retry(relaxed_question)
    except Exception:
        return result
    if second.status != "success" or second.data is None or second.data.row_count == 0:
        return result
    note = relaxed_note(clause)
    second.question = request.question
    if second.answer is not None:
        second.answer = second.answer.model_copy(update={"summary": f"{note} {second.answer.summary or ''}".strip()})
    if second.metadata is not None:
        second.metadata.assumptions = [note, *second.metadata.assumptions]
        if second.metadata.how_computed is not None:
            second.metadata.how_computed.assumptions = [note, *second.metadata.how_computed.assumptions]
    return second


def _split_parallel_enabled() -> bool:
    """SECUREQUERY_SPLIT_PARALLEL (default on): the parts of a split question run at the same time."""
    return os.getenv("SECUREQUERY_SPLIT_PARALLEL", "on").strip().lower() not in {"off", "0", "false", "no"}


def _split_first_enabled() -> bool:
    """SECUREQUERY_SPLIT_FIRST (default on): a follow-on request with its own grouping is asked as its own question from the
    start, not only after the whole question has failed."""
    return os.getenv("SECUREQUERY_SPLIT_FIRST", "on").strip().lower() not in {"off", "0", "false", "no"}


def _answer_parts(pieces: list[str], run_one, on_status=None) -> list[FinalResult]:
    """Answer every part, at the same time when more than one part runs, and return them in the order of `pieces`.
    A part that raises becomes an error result so it cannot take the others down."""
    many = len(pieces) > 1
    accepts_status = "status" in inspect.signature(run_one).parameters
    names = call_budget.begin_split(len(pieces)) if many else [""]  # the parts share the question's one budget

    def answer(position: int, piece: str) -> FinalResult:
        try:
            with call_budget.part(names[position]):
                if accepts_status and on_status is not None and many:
                    # Statuses from parts that run together would be indistinguishable without a label.
                    return run_one(piece, status=lambda text: on_status(f"Part {position + 1}: {text}"))
                return run_one(piece)
        except Exception:
            return build_error_final_result(
                question=piece, error="This part of the question could not be completed.", task_type="both"
            )

    if many and _split_parallel_enabled():
        with ThreadPoolExecutor(max_workers=min(len(pieces), 3)) as pool:
            futures = [pool.submit(call_budget.bind(answer), position, piece) for position, piece in enumerate(pieces)]  # keeps the log tag
            return [future.result() for future in futures]
    return [answer(position, piece) for position, piece in enumerate(pieces)]


def _with_parts_when_it_fails(request: QueryRequest, result: FinalResult, run_one, on_status=None) -> FinalResult:
    """When the whole question could not be answered and it has a separate follow-on request ("Additionally, ..."), answer
    each part on its own through the same two-method check. The first verified part becomes the answer (labelled with the
    original question) and the other parts, verified or not, are listed in `parts`. If no part is verified the original
    failed answer is kept. An answer that already succeeded is never split."""
    from question.split_question import split_parts

    cross = result.metadata.cross_check if result.metadata else None
    failed = result.status == "error" or (cross is not None and cross.status == "disagreed")
    pieces = split_parts(request.question) if failed else []
    if len(pieces) < 2:
        return result
    answered = _answer_parts(pieces, run_one, on_status)
    return _combine_parts(request, pieces, answered, keep=result)


def _combine_parts(request: QueryRequest, pieces: list[str], answered: list[FinalResult],
                   keep: FinalResult | None = None) -> FinalResult:
    """The first verified part (in the order of the parts) becomes the answer, labelled with the original question, and
    the other parts, verified or not, are listed in `parts`. When no part is verified, `keep` (the earlier failed answer)
    is returned if there is one; otherwise the first part's own failed result is returned with the other parts attached,
    so each part's reason is visible."""
    from question.split_question import PARTS_NOTE

    for piece, one in zip(pieces, answered):
        one.question = piece

    def verified(one: FinalResult) -> bool:
        check = one.metadata.cross_check if one.metadata else None
        return one.status == "success" and check is not None and check.status == "agreed"

    first = next((one for one in answered if verified(one)), None)
    if first is None:
        if keep is not None:
            return keep
        first = answered[0]
        first.question = request.question
        first.parts = list(answered[1:])
        return first
    first.question = request.question
    if first.answer is not None:
        first.answer = first.answer.model_copy(update={"summary": f"{PARTS_NOTE} {first.answer.summary or ''}".strip()})
    if first.metadata is not None:
        first.metadata.assumptions = [PARTS_NOTE, *first.metadata.assumptions]
    first.parts = [one for one in answered if one is not first]
    return first


def _run_sql_agent(request: QueryRequest, mounted: MountedDataset, on_status=None, _relaxing: bool = False,
                   _splitting: bool = False) -> FinalResult:
    """Stage 1, with the model-call budget: one budget per question. The parts of a split question and a relaxed retry
    share the question's budget (see core.call_budget: a split raises the total and gives each part a floor)."""
    # One log tag per question (see sql_agent.config): a relaxed retry keeps the question's tag, a part of a split
    # question gets the parent's tag plus a suffix when it runs in a thread that inherited it.
    parent = request_tag.get()
    # A request that already set the tag (so the chart stage, which runs after this one, carries the same tag) keeps it.
    tag = parent if (parent and (not _splitting or _relaxing)) else new_request_tag(parent if _splitting else "")
    with use_request_tag(tag), call_budget.question_budget():
        result = _run_sql_agent_inner(request, mounted, on_status, _relaxing, _splitting)
        return result if _splitting else _with_general_part(result, call_budget.memo().get("general_part"))


def _with_general_part(result: FinalResult, part: str | None) -> FinalResult:
    """Adds the no-data part of a mixed question under a verified answer, labelled as not checked against the data."""
    if not part or result.status != "success" or result.answer is None:
        return result
    label = "About the rest of your question (general information, not checked against the data):"
    summary = f"{result.answer.summary or ''}\n\n{label}\n{part}".strip()
    result.answer = result.answer.model_copy(update={"summary": summary})
    return result


def _run_sql_agent_inner(request: QueryRequest, mounted: MountedDataset, on_status=None, _relaxing: bool = False,
                         _splitting: bool = False) -> FinalResult:
    """Stage 1: write, verify and independently cross-check the SQL. Produces the answer and data, no charts."""
    task_type = "both"
    if demo.is_demo():
        # Scripted answers through the real checks; no AI service is called.
        agents = demo.demo_agents(request.question, mounted.frame, mounted.dictionary)
        if agents is None:
            return build_error_final_result(question=request.question, error=demo.DEMO_DECLINE)
        return _checked_result(request, mounted, *agents, demo_mode=True, on_status=on_status)

    model_provider = get_active_model_provider()
    configuration = get_model_selection_status(model_provider)
    if not configuration["configured"]:
        # Names of the missing settings only, never their values.
        missing = ", ".join(configuration["missing"])
        return build_error_final_result(
            question=request.question,
            error=f"The AI model isn't set up yet. Missing settings: {missing}.",
            task_type=task_type,
        )
    asked_already = call_budget.memo()  # the parts and the relaxed rerun belong to a question already found to be about data
    if request.scope is None and not asked_already.get("routed"):
        asked_already["routed"] = True
        general = _general_answer_if_not_a_data_question(request, mounted, model_provider, on_status)
        if general is not None:
            return general
    if forge_enabled():
        # Experimental: the forge pipeline (pandas writer + pandas checker) instead of the LangGraph SQL agent.
        return run_forge_pipeline(request.question, mounted.frame, mounted.dictionary, model_provider)
    try:
        workflow = create_sql_workflow(model_provider=model_provider)
        history = [t.model_dump() for t in request.conversation_history]

        def run_sql_agent(feedback: str | None) -> FinalResult:
            return ask_agent(
                workflow,
                request.question,
                task_type=task_type,
                dataset=mounted.frame,
                data_dictionary=mounted.dictionary,
                conversation_history=history,
                scope_note=SCOPE_NOTE if request.scope else None,
                feedback=feedback,
            ).result

        def run_one_part(part, status=None):
            return _run_sql_agent(request.model_copy(update={"question": part}), mounted, status or on_status,
                                  _splitting=True)

        if not cross_check_enabled():
            return _unchecked_result(request, run_sql_agent)
        from question.split_question import follow_on_has_own_grouping, split_parts

        if (not _splitting and not _relaxing and request.scope is None and _split_first_enabled()
                and follow_on_has_own_grouping(request.question)):
            # A follow-on with its own grouping is a second table: ask each part on its own from the start.
            pieces = split_parts(request.question)
            return _combine_parts(request, pieces, _answer_parts(pieces, run_one_part, on_status))
        # The second method: a pandas checker (default) or the separate SQL checker (SECUREQUERY_CHECKER=llm).
        checker = make_llm_sql_checker(model_provider) if checker_kind() == "llm" else make_checker(checker_llm(model_provider))
        result = _checked_result(
            request, mounted, run_sql_agent, checker,
            conversation_history=history, scope_note=SCOPE_NOTE if request.scope else None,
            on_status=on_status,
        )
        if not _relaxing:
            result = _with_minimum_rule_left_out(
                request, result,
                lambda relaxed: _run_sql_agent(request.model_copy(update={"question": relaxed}), mounted, on_status,
                                               _relaxing=True, _splitting=True),
            )
        if not _splitting:  # a part is never split again
            result = _with_parts_when_it_fails(request, result, run_one_part, on_status)
        return result
    except Exception as exc:
        return build_error_final_result(
            question=request.question,
            error=f"The request could not be completed ({type(exc).__name__}).",
            task_type=task_type,
        )


def _run_visualization_agent(
    result: FinalResult, mounted: MountedDataset | None = None, *, scoped: bool = False
) -> FinalResult:
    """Stage 2: choose charts for the SQL agent's output. A failure here never fails the query."""
    if result.status != "success" or result.answer is None or result.answer.type != "table":
        return result
    try:
        # A scoped table holds one patient's measurements, so no data profile goes to the model.
        agent = None if scoped else create_visualization_agent(model_provider=get_active_model_provider())
    except Exception:
        logger.exception("VIZ AGENT UNAVAILABLE | using data-based chart inference")
        agent = None
    try:
        return visualize_result(
            agent,
            result,
            cohort_file=mounted.cohort_file_name if mounted else None,
            fix_steps=mounted.fix_steps if mounted else None,
            # The script and the Run endpoint use the whole cohort, so they would not match a scoped answer.
            with_code=not scoped,
            code_on_demand=True,
        )
    except Exception:
        logger.exception("VIZ FAILED | returning the table")
        return result


def _storable_request(request: QueryRequest) -> bool:
    """A follow-up depends on the earlier turns and a scoped question on one patient: neither is stored or reused."""
    return not request.conversation_history and request.scope is None


def _stored_answer(request: QueryRequest, mounted: MountedDataset) -> FinalResult | None:
    """The verified answer stored for this exact question on this data, or None. No model call is made for a hit."""
    if request.fresh or not _storable_request(request):
        return None
    found = answer_store.lookup(getattr(mounted, "fingerprint", ""), request.question, get_active_model_provider())
    if found is None:
        return None
    try:
        result = FinalResult.model_validate(found["result"])
    except Exception:  # a stored answer from an older shape: treat as a miss
        return None
    if result.metadata is None:
        return None
    result.metadata.reused = Reused(at=found["created_at"], calls_saved=found["calls"], tokens_saved=found["tokens"])
    if found["answer_id"] and result.metadata.sql:
        # the id the client will rate under must still be known to the feedback route after a restart
        _remember_checked_answer(request.question, result.metadata.sql, mounted.frame.columns, found["answer_id"])
    return result


# Answers waiting for a clinician's thumbs-up: the whole answer (question, SQL, table, charts) with the dataset it was for.
# A model answers a little differently every time, so only an answer a person confirmed is kept for reuse.
MAX_AWAITING_CONFIRMATION = 200
_awaiting: dict[str, dict[str, Any]] = {}


def _remember_answer(request: QueryRequest, mounted: MountedDataset, shown: FinalResult,
                     budget: call_budget.Budget | None) -> None:
    """Hold an answer both methods agreed on (after the chart stage, so the charts are kept too) until it is confirmed
    with a thumbs-up, which saves it to the store (see `feedback`). SECUREQUERY_ANSWER_STORE_AUTO=on saves it at once."""
    meta = shown.metadata
    if not _storable_request(request) or shown.status != "success" or meta is None or meta.reused is not None:
        return
    if meta.cross_check is None or meta.cross_check.status != "agreed":
        return
    tokens = (budget.tokens["in"] + budget.tokens["out"]) if budget else 0
    entry = {
        "dataset_id": request.dataset_id, "fingerprint": getattr(mounted, "fingerprint", ""), "question": request.question,
        "provider": get_active_model_provider(), "result": shown.model_dump(mode="json"),
        "calls": (budget.total_calls or None) if budget else None, "tokens": tokens or None,
    }
    if answer_store.auto_save():
        _save_answer(meta.answer_id, entry)
    elif meta.answer_id:
        with _checked_lock:
            _awaiting[meta.answer_id] = entry
            while len(_awaiting) > MAX_AWAITING_CONFIRMATION:
                _awaiting.pop(next(iter(_awaiting)))


def _save_answer(answer_id: str | None, entry: dict[str, Any]) -> bool:
    return answer_store.store(
        entry["dataset_id"], entry["fingerprint"], entry["question"], entry["provider"], entry["result"],
        answer_id=answer_id, calls=entry["calls"], tokens=entry["tokens"],
    )


def _query(request: QueryRequest) -> QueryResponse:
    mounted = _scoped(_find_dataset(request), request.scope)
    stored = _stored_answer(request, mounted)
    if stored is not None:
        return QueryResponse(result=stored, scope=request.scope)
    # One log tag for both stages, so the chart stage's lines and tokens belong to the question that produced them.
    with use_request_tag(new_request_tag()):
        with call_budget.question_budget() as budget:
            result = _run_sql_agent(request, mounted)
        charted = _run_visualization_agent(result, mounted, scoped=request.scope is not None)
    _remember_answer(request, mounted, charted, budget)
    return QueryResponse(result=charted, scope=request.scope)


STREAM_KEEPALIVE_SECONDS = 15


def _question_timeout() -> float | None:
    """SECUREQUERY_QUESTION_TIMEOUT_SECONDS: the longest a streamed question may run (default 1200; 0 or off = no limit).
    A model call that never returns would otherwise keep the stream open on heartbeats for ever."""
    raw = os.getenv("SECUREQUERY_QUESTION_TIMEOUT_SECONDS", "").strip().lower()
    if raw in {"0", "off", "none", "false", "no"}:
        return None
    try:
        return float(raw) if raw else 1200.0
    except ValueError:
        return 1200.0


def _event(event_type: str, **payload: Any) -> str:
    return f"data: {json.dumps({'type': event_type, **payload}, ensure_ascii=False)}\n\n"


# Reports stay on the backend's own disk (inside Azure for real data). No result rows are stored.
DATA_TEAM_REPORTS = Path(__file__).resolve().parents[1] / "data_team_reports.jsonl"
_reports_lock = threading.Lock()


class DataTeamReport(BaseModel):
    """A 'this answer is wrong' report: the question, an optional reason and the SQL. Never rows."""
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=4_000)
    reason: str | None = Field(default=None, max_length=500)
    sql: str | None = Field(default=None, max_length=20_000)


@app.post("/v1/data-team-report")
def data_team_report(report: DataTeamReport) -> dict[str, bool]:
    """Append a report to the data-team file for later review."""
    line = {"time": datetime.now(timezone.utc).isoformat(), **report.model_dump()}
    with _reports_lock, DATA_TEAM_REPORTS.open("a") as file:
        file.write(json.dumps(line) + "\n")
    return {"saved": True}


# Answers both checks agreed on, kept on the server so a thumbs-up can't save anything else.
MAX_CHECKED_ANSWERS = 1_000
_checked_answers: dict[str, dict[str, str]] = {}
_checked_lock = threading.Lock()


def _remember_checked_answer(question: str, sql: str, columns, answer_id: str | None = None) -> str:
    answer_id = answer_id or uuid.uuid4().hex
    with _checked_lock:
        _checked_answers[answer_id] = {"question": question, "sql": sql, "schema": examples.schema_key(columns)}
        while len(_checked_answers) > MAX_CHECKED_ANSWERS:
            _checked_answers.pop(next(iter(_checked_answers)))
    return answer_id


class Feedback(BaseModel):
    """A clinician's thumbs up or down on one checked answer, named by its server-side id."""

    model_config = ConfigDict(extra="forbid")

    answer_id: str = Field(min_length=1, max_length=64)
    rating: Literal["up", "down"]
    note: str | None = Field(default=None, max_length=500)


@app.post("/v1/feedback")
def feedback(item: Feedback) -> dict[str, bool]:
    """Record a thumbs up or down on a checked answer by its server-side id: 'up' saves it as an example, 'down' drops it
    from the store and reports it.
    """
    if item.rating == "down":
        answer_store.delete_answer(item.answer_id)  # a 'not right' answer must not be served again
        with _checked_lock:
            _awaiting.pop(item.answer_id, None)
    with _checked_lock:
        answer = _checked_answers.get(item.answer_id)
    if answer is None:
        raise HTTPException(status_code=422, detail="Only answers both checks agreed on can be rated")
    if item.rating == "up":
        with _checked_lock:
            confirmed = _awaiting.pop(item.answer_id, None)
        reused = confirmed is not None and _save_answer(item.answer_id, confirmed)  # reused from now on, SQL and charts included
        example = examples.save(examples.EXAMPLES_PATH, answer["question"], answer["sql"], answer["schema"])
        if not (reused or example):
            raise HTTPException(status_code=422, detail="This answer can't be saved as an example")
        return {"saved": True}
    reason = "Clinician marked this answer as not right" + (f": {item.note}" if item.note else ".")
    return data_team_report(DataTeamReport(question=answer["question"], reason=reason[:500], sql=answer["sql"]))


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "securequery-agent-api"}


@app.get("/v1/model")
def model_selection() -> dict[str, object]:
    return get_model_selection_status()


@app.post("/v1/model")
def select_model(request: ModelSelectionRequest) -> dict[str, object]:
    return set_active_model_provider(request.provider)


@app.post("/v1/connection/test")
def test_model_connection() -> dict[str, Any]:
    """Test the active model with a short structured request and no dataset data."""
    provider = get_active_model_provider()
    configuration = get_model_selection_status(provider)
    if not configuration["configured"]:
        missing = configuration["missing"]
        return {
            "provider": provider,
            "label": configuration["label"],
            "status": "not_configured",
            "message": "Complete the backend settings for this model provider, then restart the API if you changed its environment.",
            "missing": missing,
        }

    try:
        result = probe_structured_model(model_provider=provider)
        if not result.ok:
            raise ValueError("Model returned an unexpected structured response")
    except Exception as exc:
        logger.warning("MODEL CONNECTION TEST FAILED | provider=%s error=%s", provider, type(exc).__name__)
        detail = (
            "Check that llama.cpp is running at LLAMA_CPP_BASE_URL with Gemma 4 E2B loaded."
            if provider == "llama_cpp"
            else "Check the Azure endpoint, deployment, API version, and key."
        )
        return {
            "provider": provider,
            "label": configuration["label"],
            "status": "failed",
            "message": f"The model did not complete the structured response check. {detail}",
            "missing": [],
        }

    return {
        "provider": provider,
        "label": configuration["label"],
        "status": "connected",
        "message": f"{configuration['label']} responded with the structured output required by the agent.",
        "missing": [],
    }


@app.post("/v1/datasets/mount", response_model=MountResponse)
def mount_dataset(request: MountRequest) -> MountResponse:
    """Parse and check an uploaded cohort and dictionary, apply the accepted fixes and keep the dataset for later
    questions. Returns 422 with the problem when it cannot be mounted.
    """
    try:
        mounted = _parse_dataset(request)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    issues = find_issues(mounted.frame, mounted.columns)
    issue_ids = {issue.id for issue in issues}
    accepted = set(request.accepted_issue_ids)
    if len(accepted) != len(request.accepted_issue_ids) or accepted - issue_ids:
        raise HTTPException(status_code=422, detail="Accepted data check IDs do not match this dataset")
    if issues and not request.confirm_issues:
        return MountResponse(
            dataset_id=request.dataset_id,
            table_name=TABLE_NAME,
            row_count=len(mounted.frame),
            column_count=len(mounted.frame.columns),
            confirmation_required=True,
            issues=[_issue_payload(issue) for issue in issues],
            dictionary_notes=mounted.dictionary_notes,
        )

    frame = mounted.frame
    if accepted:
        frame, _ = apply_fixes(frame, issues, accepted)
    mounted = MountedDataset(
        frame,
        mounted.dictionary,
        mounted.columns,
        cohort_file_name=mounted.cohort_file_name,
        dictionary_notes=mounted.dictionary_notes,
        fix_steps=[
            {"action": i.action, "column": i.column, "detail": i.detail}
            for i in issues
            if i.id in accepted
        ],
    )
    mounted.fingerprint = answer_store.fingerprint(mounted.frame, mounted.dictionary)
    with _datasets_lock:
        _datasets[request.dataset_id] = mounted
    return MountResponse(
        dataset_id=request.dataset_id,
        table_name=TABLE_NAME,
        row_count=len(frame),
        column_count=len(frame.columns),
        issues=[_issue_payload(issue) for issue in issues],
        applied_issue_ids=sorted(accepted),
        dictionary_notes=mounted.dictionary_notes,
    )


@app.get("/v1/datasets/{dataset_id}/schema", response_model=SchemaResponse)
def dataset_schema(dataset_id: str) -> SchemaResponse:
    mounted = _find_dataset(dataset_id)
    with duckdb.connect(":memory:") as conn:
        conn.register(TABLE_NAME, mounted.frame)
        described = conn.execute(f"DESCRIBE {TABLE_NAME}").fetchall()
    columns = []
    for name, dtype, *_ in described:
        info = mounted.columns.get(str(name))
        columns.append(
            SchemaColumn(
                name=str(name),
                type=str(dtype),
                description=(info.description or None) if info else None,
            )
        )
    return SchemaResponse(
        dataset_id=dataset_id,
        table_name=TABLE_NAME,
        row_count=len(mounted.frame),
        columns=columns,
    )


@app.post("/v1/viz/code", response_model=VizCodeResponse)
def viz_code(request: VizCodeRequest) -> VizCodeResponse:
    """Scripts for a chart type the user switched to. The server re-validates the SQL and the chart."""
    mounted = _find_dataset(request)
    try:
        scripts = chart_scripts(
            frame=mounted.frame,
            dictionary=mounted.dictionary,
            sql=request.sql,
            presentation=request.presentation,
            cohort_file=mounted.cohort_file_name,
            fix_steps=mounted.fix_steps,
        )
    except RenderError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    return VizCodeResponse(python_code=scripts["plotly"], python_code_seaborn=scripts["seaborn"])


@app.post("/v1/viz/run", response_model=VizRunResponse)
def viz_run(request: VizRunRequest) -> VizRunResponse:
    """Render a chart to PNG. The server rebuilds and runs the script itself; no client code is executed."""
    mounted = _find_dataset(request)
    try:
        png = render_chart_png(
            frame=mounted.frame,
            dictionary=mounted.dictionary,
            sql=request.sql,
            presentation=request.presentation,
            library=request.library,
        )
    except RenderError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    return VizRunResponse(image_base64=base64.b64encode(png).decode("ascii"))


@app.post("/v1/sql/run", response_model=SandboxRunResponse)
def sandbox_run(request: SandboxRunRequest) -> SandboxRunResponse:
    """Run user-edited SQL. No model is involved; the same safety validators apply."""
    mounted = _find_dataset(request)
    result = run_sandbox_sql(mounted.frame, mounted.dictionary, request.sql, request.max_rows)
    return SandboxRunResponse(
        status=result["status"],
        columns=result.get("columns", []),
        rows=result.get("rows", []),
        row_count=result.get("row_count", 0),
        truncated=bool(result.get("truncated", False)),
        elapsed_ms=result.get("elapsed_ms", 0),
        stage=result.get("stage"),
        error=result.get("error"),
        sql=result.get("sql"),
    )


@app.get("/v1/python/info", response_model=PythonInfoResponse)
def python_info() -> PythonInfoResponse:
    """Whether Python mode is on, and the module allow-list the UI should show (single source: py_sandbox.policy)."""
    return PythonInfoResponse(**sandbox_info())


@app.post("/v1/python/run", response_model=PythonRunResponse)
def python_run(request: PythonRunRequest) -> PythonRunResponse:
    """Run user-written Python in a restricted child process. No model is involved."""
    if not python_sandbox_enabled():
        raise HTTPException(status_code=404, detail="Python mode is disabled on this server")
    mounted = _find_dataset(request)
    try:
        result = run_python(mounted.frame, mounted.dictionary, request.code)
    except PythonBusy as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None
    return PythonRunResponse(**result)


@app.post("/v1/query", response_model=QueryResponse)
def query(request: QueryRequest) -> QueryResponse:
    return _query(request)


@app.post("/v1/query/stream")
def query_stream(request: QueryRequest) -> StreamingResponse:
    def events():
        yield _event("progress", message="Running the SQL agent", phase="running")
        try:
            mounted = _scoped(_find_dataset(request), request.scope)
        except HTTPException as exc:
            yield _event("error", message=str(exc.detail))
            return
        except Exception as exc:  # never end the stream silently: an unexpected failure still gets an error event
            yield _event("error", message=f"The request could not be completed ({type(exc).__name__}).")
            return
        stored = _stored_answer(request, mounted)
        if stored is not None:
            yield _event("progress", message="Reusing a verified answer", phase="checking")
            yield _event("result", payload=QueryResponse(result=stored, scope=request.scope).model_dump(mode="json"))
            return
        # The check runs in a worker thread so its status lines can be streamed while it works.
        updates: queue.Queue = queue.Queue()
        box: dict[str, FinalResult] = {}
        budgets: dict[str, call_budget.Budget] = {}
        tag = new_request_tag()  # the SQL stage and the chart stage log under the same tag

        def work() -> None:
            try:
                with use_request_tag(tag), call_budget.question_budget() as budget:
                    budgets["budget"] = budget
                    box["result"] = _run_sql_agent(request, mounted, on_status=lambda text: updates.put(text))
            except Exception as exc:  # _run_sql_agent handles its own errors; this is a last resort
                box["result"] = build_error_final_result(
                    question=request.question, error=f"The request could not be completed ({type(exc).__name__}).")
            finally:
                updates.put(None)

        threading.Thread(target=work, daemon=True).start()
        limit = _question_timeout()
        deadline = time.monotonic() + limit if limit else None
        try:
            while True:
                try:
                    text = updates.get(timeout=STREAM_KEEPALIVE_SECONDS)
                except queue.Empty:
                    if deadline is not None and time.monotonic() > deadline:
                        if "budget" in budgets:
                            budgets["budget"].cancel()  # the question stops at its next model request
                        yield _event("error", message="The question took longer than this server allows, so no checked "
                                                      "answer is shown. Try a simpler question or ask again.")
                        return
                    # A model call can take minutes with nothing to report. A comment line keeps the connection open
                    # (proxies and the web server drop an idle stream after about five minutes); the app ignores it.
                    yield ": keepalive\n\n"
                    continue
                if text is None:
                    break
                yield _event("progress", message=text, phase="checking")
        finally:
            # The client went away (the generator is closed while the check still runs): stop spending model calls
            # on a question nobody is waiting for.
            if "result" not in box and "budget" in budgets:
                budgets["budget"].cancel()
        sql_result = box.get("result") or build_error_final_result(
            question=request.question, error="The request could not be completed (the check stopped early).")
        if sql_result.status == "success" and sql_result.answer and sql_result.answer.type == "table":
            yield _event("progress", message="Choosing the best chart", phase="visualizing")
        try:
            with use_request_tag(tag):
                response = QueryResponse(
                    result=_run_visualization_agent(sql_result, mounted, scoped=request.scope is not None),
                    scope=request.scope,
                )
            payload = response.model_dump(mode="json")
            _remember_answer(request, mounted, response.result, budgets.get("budget"))
        except Exception as exc:  # never end the stream silently; the type name carries no data
            yield _event("error", message=f"The request could not be completed ({type(exc).__name__}).")
            return
        yield _event("result", payload=payload)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
