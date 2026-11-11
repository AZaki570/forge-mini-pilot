"""FastAPI adapter between SecureQuery and the existing SQL agent."""
from __future__ import annotations

import csv
import json
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from sql_agent.agent import (
    ask_agent,
    classify_task,
    create_sql_workflow,
    get_active_model_provider,
    get_model_selection_status,
    set_active_model_provider,
)
from sql_agent import examples
from sql_agent.config import logger
from sql_agent.result_builder import build_error_final_result
from sql_agent.state import FinalResult
from sql_agent.tools.database import TABLE_NAME
from forge.agents import make_checker
from verification.checker_llm import checker_llm
from verification import demo
from verification.cross_check import cross_check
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

MAX_CSV_LENGTH = 20_000_000
DATASET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class MountRequest(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=128)
    cohort_file_name: str = Field(default="cohort.csv", max_length=255)
    dictionary_file_name: str = Field(default="dictionary.csv", max_length=255)
    cohort_csv: str = Field(min_length=1, max_length=MAX_CSV_LENGTH)
    dictionary_csv: str = Field(min_length=1, max_length=MAX_CSV_LENGTH)
    confirm_issues: bool = False
    accepted_issue_ids: list[str] = Field(default_factory=list, max_length=1_000)


class QueryRequest(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=4_000)


class ModelSelectionRequest(BaseModel):
    provider: Literal["azure", "llama_cpp"]


class PrepIssuePayload(BaseModel):
    id: str
    column: str
    question: str
    action: Literal["set_missing", "rename"]
    detail: dict[str, Any]


class MountResponse(BaseModel):
    dataset_id: str
    table_name: str
    row_count: int
    column_count: int
    confirmation_required: bool = False
    issues: list[PrepIssuePayload] = Field(default_factory=list)
    applied_issue_ids: list[str] = Field(default_factory=list)


class QueryResponse(BaseModel):
    result: FinalResult


@dataclass
class MountedDataset:
    frame: pd.DataFrame
    dictionary: pd.DataFrame
    columns: dict[str, ColumnInfo]


app = FastAPI(title="SecureQuery SQL Agent API", version="0.1.0")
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
    if "patient_id" not in frame.columns:
        raise ValueError('Cohort CSV must include the "patient_id" column expected by this agent')
    return frame


def _normalized_header(value: str) -> str:
    return re.sub(r"\s+", "_", value.strip().lower())


def _dictionary_frame(text: str, cohort: pd.DataFrame) -> pd.DataFrame:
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

    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for source_row in source.to_dict(orient="records"):
        variable = str(source_row.get("variable", "")).strip()
        if not variable:
            continue
        if variable.casefold() in seen:
            raise ValueError("Dictionary variable names must be unique")
        seen.add(variable.casefold())

        source_type = str(source_row.get("type") or source_row.get("kind") or "").strip().lower()
        if source_type in {"continuous", "float", "numeric"}:
            data_type = "numeric"
        elif source_type in {"integer", "categorical", "binary", "date", "string"}:
            data_type = source_type
        elif variable in cohort and pd.api.types.is_numeric_dtype(cohort[variable]):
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

        description = str(source_row.get("description", "")).strip()
        if not description:
            description = str(source_row.get("label", variable)).strip()
            extra = [source_row.get("collection_method", ""), source_row.get("validation_rule", "")]
            description = ". ".join(
                [description, *(str(item).strip() for item in extra if str(item).strip())]
            )

        rows.append({
            "variable": variable,
            "level": str(source_row.get("level", "")).strip() or "Unspecified",
            "type": data_type,
            "units_or_values": units,
            "description": description,
        })

    if not rows:
        raise ValueError("Dictionary CSV must include at least one variable row")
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
    return pd.DataFrame(rows)


def _parse_dataset(request: MountRequest) -> MountedDataset:
    if not DATASET_ID.fullmatch(request.dataset_id):
        raise ValueError("dataset_id contains unsupported characters")
    cohort = _read_cohort(request.cohort_csv)
    dictionary = _dictionary_frame(request.dictionary_csv, cohort)
    return MountedDataset(cohort, dictionary, parse_dictionary(dictionary))


def _checked_query(request: QueryRequest, mounted: MountedDataset, run_sql_agent, checker, *,
                   task_type: str | None, demo_mode: bool = False) -> QueryResponse:
    """Runs the independent cross-check, then records the outcome. Shared by real and demo mode."""
    try:
        # Every answer is checked by an independent second method before it is shown.
        result = cross_check(
            request.question,
            frame=mounted.frame,
            dictionary=mounted.dictionary,
            run_sql_agent=run_sql_agent,
            checker=checker,
        )
    except Exception as exc:
        return QueryResponse(result=build_error_final_result(
            question=request.question, error=f"The request could not be completed ({type(exc).__name__}).",
            task_type=task_type))
    if demo_mode and result.metadata:
        result.metadata.assumptions = [*result.metadata.assumptions, demo.DEMO_NOTE]
    cross = result.metadata.cross_check if result.metadata else None
    if cross and cross.status == "agreed" and result.metadata.sql:
        result.metadata.answer_id = _remember_checked_answer(
            request.question, result.metadata.sql, mounted.frame.columns
        )
    try:
        log_question(QUESTION_LOG, dataset_id=request.dataset_id, question=request.question, result=result)
    except Exception:  # the history is useful, but never worth losing an answer over
        logger.warning("QUESTION LOG FAILED")
    return QueryResponse(result=result)


def _query(request: QueryRequest) -> QueryResponse:
    if not DATASET_ID.fullmatch(request.dataset_id):
        raise HTTPException(status_code=422, detail="dataset_id contains unsupported characters")
    with _datasets_lock:
        mounted = _datasets.get(request.dataset_id)
    if mounted is None:
        raise HTTPException(status_code=404, detail="Dataset is not mounted; upload it again and retry")

    task_type = None
    if demo.is_demo():
        # Scripted answers through the real checks; no AI service is called.
        agents = demo.demo_agents(request.question, mounted.frame, mounted.dictionary)
        if agents is None:
            return QueryResponse(result=build_error_final_result(question=request.question, error=demo.DEMO_DECLINE))
        return _checked_query(request, mounted, *agents, task_type="sql_only", demo_mode=True)

    model_provider = get_active_model_provider()
    configuration = get_model_selection_status(model_provider)
    if not configuration["configured"]:
        # Names of the missing settings only, never their values.
        missing = ", ".join(configuration["missing"])
        return QueryResponse(
            result=build_error_final_result(
                question=request.question,
                error=f"The AI model isn't set up yet. Missing settings: {missing}.",
                task_type=None,
            )
        )
    try:
        # Classification is a separate first call, before the SQL workflow starts.
        task_type = classify_task(
            request.question,
            model_provider=model_provider,
        ).task_type
        workflow = create_sql_workflow(model_provider=model_provider)

        def run_sql_agent(feedback: str | None) -> FinalResult:
            return ask_agent(
                workflow,
                request.question,
                task_type=task_type,
                dataset=mounted.frame,
                data_dictionary=mounted.dictionary,
                feedback=feedback,
            ).result

        return _checked_query(request, mounted, run_sql_agent, make_checker(checker_llm(model_provider)),
                              task_type=task_type)
    except Exception as exc:
        logger_message = f"The request could not be completed ({type(exc).__name__})."
        return QueryResponse(
            result=build_error_final_result(
                question=request.question,
                error=logger_message,
                task_type=task_type,
            )
        )


def _event(event_type: str, **payload: Any) -> str:
    return f"data: {json.dumps({'type': event_type, **payload}, ensure_ascii=False)}\n\n"


# Reports stay on the backend's own disk (inside Azure for real data). No result rows are stored.
DATA_TEAM_REPORTS = Path(__file__).resolve().parents[1] / "data_team_reports.jsonl"
_reports_lock = threading.Lock()


class DataTeamReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=4_000)
    reason: str | None = Field(default=None, max_length=500)
    sql: str | None = Field(default=None, max_length=20_000)


@app.post("/v1/data-team-report")
def data_team_report(report: DataTeamReport) -> dict[str, bool]:
    line = {"time": datetime.now(timezone.utc).isoformat(), **report.model_dump()}
    with _reports_lock, DATA_TEAM_REPORTS.open("a") as file:
        file.write(json.dumps(line) + "\n")
    return {"saved": True}


# Answers both checks agreed on, kept on the server so a thumbs-up can't save anything else.
MAX_CHECKED_ANSWERS = 1_000
_checked_answers: dict[str, dict[str, str]] = {}
_checked_lock = threading.Lock()


def _remember_checked_answer(question: str, sql: str, columns) -> str:
    answer_id = uuid.uuid4().hex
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
    with _checked_lock:
        answer = _checked_answers.get(item.answer_id)
    if answer is None:
        raise HTTPException(status_code=422, detail="Only answers both checks agreed on can be rated")
    if item.rating == "up":
        if not examples.save(examples.EXAMPLES_PATH, answer["question"], answer["sql"], answer["schema"]):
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
        result = classify_task(
            "Connection check only. Return task_type sql_only. Do not analyze any data.",
            model_provider=provider,
        )
        if result.task_type != "sql_only":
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
        )

    frame = mounted.frame
    if accepted:
        frame, _ = apply_fixes(frame, issues, accepted)
    mounted = MountedDataset(frame, mounted.dictionary, mounted.columns)
    with _datasets_lock:
        _datasets[request.dataset_id] = mounted
    return MountResponse(
        dataset_id=request.dataset_id,
        table_name=TABLE_NAME,
        row_count=len(frame),
        column_count=len(frame.columns),
        issues=[_issue_payload(issue) for issue in issues],
        applied_issue_ids=sorted(accepted),
    )


@app.post("/v1/query", response_model=QueryResponse)
def query(request: QueryRequest) -> QueryResponse:
    return _query(request)


@app.post("/v1/query/stream")
def query_stream(request: QueryRequest) -> StreamingResponse:
    def events():
        yield _event("progress", message="Classifying the request", phase="classifying")
        try:
            response = _query(request)
        except HTTPException as exc:
            yield _event("error", message=str(exc.detail))
            return
        yield _event("result", payload=response.model_dump(mode="json"))

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
