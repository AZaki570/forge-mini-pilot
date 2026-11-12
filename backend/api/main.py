"""FastAPI adapter between SecureQuery and the existing SQL agent."""
from __future__ import annotations

import base64
import csv
import json
import re
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from io import StringIO
from typing import Any, Literal

import duckdb
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from sql_agent.agent import (
    ask_agent,
    create_sql_workflow,
    get_active_model_provider,
    get_model_selection_status,
    probe_structured_model,
    set_active_model_provider,
)
from sql_agent.config import logger
from sql_agent.result_builder import build_error_final_result
from sql_agent.state import FinalResult
from sql_agent.tools.database import TABLE_NAME
from sql_agent.tools.execution import MAX_RESULT_ROWS, run_sandbox_sql
from viz_agent import create_visualization_agent, visualize_result
from viz_agent.runner import RenderError, chart_scripts, render_chart_png, warm_up

from .prep import (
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


class ConversationTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8_000)


class QueryScope(BaseModel):
    """Restrict a query to one patient: the server filters the frame, the model never sees the ID."""

    column: str = Field(min_length=1, max_length=128)
    id: str = Field(min_length=1, max_length=256)


class QueryRequest(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=128)
    scope: QueryScope | None = None
    question: str = Field(min_length=1, max_length=4_000)
    conversation_history: list[ConversationTurn] = Field(
        default_factory=list,
        max_length=24,
        description="Prior turns so follow-ups (e.g. revised bins) keep context.",
    )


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
    # Echo of the scope the server actually applied, so a client can detect an older server that ignored it.
    scope: "QueryScope | None" = None


class SandboxRunRequest(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=128)
    sql: str = Field(min_length=1, max_length=20_000)
    max_rows: int = Field(default=MAX_RESULT_ROWS, ge=1, le=MAX_RESULT_ROWS)


class SandboxRunResponse(BaseModel):
    status: Literal["success", "error"]
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    elapsed_ms: int = 0
    stage: str | None = None
    error: str | None = None


class VizRunRequest(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=128)
    library: Literal["plotly", "seaborn"]
    sql: str = Field(min_length=1, max_length=20_000)
    presentation: dict[str, Any]


class VizCodeRequest(BaseModel):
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
    name: str
    type: str
    description: str | None = None


class SchemaResponse(BaseModel):
    dataset_id: str
    table_name: str
    row_count: int
    columns: list[SchemaColumn]


@dataclass
class MountedDataset:
    frame: pd.DataFrame
    dictionary: pd.DataFrame
    columns: dict[str, ColumnInfo]
    cohort_file_name: str = "cohort.csv"
    fix_steps: list[dict[str, Any]] = field(default_factory=list)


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
    return MountedDataset(
        cohort, dictionary, parse_dictionary(dictionary), cohort_file_name=request.cohort_file_name
    )


def _find_dataset(request: QueryRequest | SandboxRunRequest | VizRunRequest | VizCodeRequest | str) -> MountedDataset:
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


def _run_sql_agent(request: QueryRequest, mounted: MountedDataset) -> FinalResult:
    """Stage 1: write, verify and execute the SQL. Produces the answer and data, no charts."""
    task_type = "both"
    try:
        output = ask_agent(
            create_sql_workflow(model_provider=get_active_model_provider()),
            request.question,
            task_type=task_type,
            dataset=mounted.frame,
            data_dictionary=mounted.dictionary,
            conversation_history=[t.model_dump() for t in request.conversation_history],
            scope_note=SCOPE_NOTE if request.scope else None,
        )
        return output.result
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
        )
    except Exception:
        logger.exception("VIZ FAILED | returning the table")
        return result


def _query(request: QueryRequest) -> QueryResponse:
    mounted = _scoped(_find_dataset(request), request.scope)
    result = _run_sql_agent(request, mounted)
    return QueryResponse(
        result=_run_visualization_agent(result, mounted, scoped=request.scope is not None),
        scope=request.scope,
    )


def _event(event_type: str, **payload: Any) -> str:
    return f"data: {json.dumps({'type': event_type, **payload}, ensure_ascii=False)}\n\n"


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
    mounted = MountedDataset(
        frame,
        mounted.dictionary,
        mounted.columns,
        cohort_file_name=mounted.cohort_file_name,
        fix_steps=[
            {"action": i.action, "column": i.column, "detail": i.detail}
            for i in issues
            if i.id in accepted
        ],
    )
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
    )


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
        sql_result = _run_sql_agent(request, mounted)
        if sql_result.status == "success" and sql_result.answer and sql_result.answer.type == "table":
            yield _event("progress", message="Choosing the best chart", phase="visualizing")
        response = QueryResponse(
            result=_run_visualization_agent(sql_result, mounted, scoped=request.scope is not None),
            scope=request.scope,
        )
        yield _event("result", payload=response.model_dump(mode="json"))

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
