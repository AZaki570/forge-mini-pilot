"""Render a chart server-side by running its generated script in an isolated child process.

Nothing the client sends is ever executed as code. The client names a dataset, a SQL
string and a chart spec; the server re-runs the SQL through the same validators and
read-only DuckDB connection as the sandbox, re-validates the chart against the real rows,
and generates the script itself (``codegen.build_scripts(run_output=...)``).

The child runs with an allow-listed environment (no API keys), a throwaway working
directory, a wall-clock timeout and its own process group, so a hung renderer (kaleido
starts Chrome) is killed with all its children. This limits what leaks and how long it
runs; it is not a filesystem or network sandbox, so the script must stay server-generated.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from typing import Any

import pandas as pd

from sql_agent.config import logger
from sql_agent.result_builder import build_success_final_result
from sql_agent.tools.execution import run_sandbox_sql

from .codegen import LIBRARIES, build_scripts
from .validate import CHART_PRESENTATION_TYPES, build_presentations, widen_to_long

RUN_TIMEOUT_SECONDS = 45.0
MAX_PNG_BYTES = 8 * 1024 * 1024
_slots = threading.BoundedSemaphore(2)
_sql_slots = threading.BoundedSemaphore(3)  # concurrent SQL re-runs for chart requests


class RenderError(Exception):
    """A failure the client should see. ``status`` is the suggested HTTP status."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def _font_cache_dir() -> str:
    """matplotlib's font cache is slow to build (~20s) and holds nothing sensitive, so keep it between runs."""
    path = os.path.join(tempfile.gettempdir(), "securequery-mpl-cache")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _child_env(workdir: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": workdir,
        "TMPDIR": workdir,
        "MPLCONFIGDIR": _font_cache_dir(),
        "MPLBACKEND": "Agg",
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    # Chrome (kaleido) needs a display-less home; nothing else is inherited.
    return env


def warm_up() -> None:
    """Build matplotlib's font cache once, in the background, so the first Run isn't ~30s."""
    try:
        subprocess.run(
            [sys.executable, "-I", "-c", "import matplotlib.pyplot, seaborn"],
            env=_child_env(tempfile.gettempdir()),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=180,
            start_new_session=True,
        )
    except Exception:
        pass


def _explain_failure(stderr: str) -> str:
    low = stderr.lower()
    if "modulenotfounderror" in low:
        found = re.search(r"No module named ['\"]?([\w.]+)", stderr)
        module = found.group(1) if found else "a required package"
        return f"The server is missing {module}. Install plotly, kaleido, seaborn and matplotlib in the backend environment."
    if "chrome" in low or "kaleido" in low:
        return (
            "Plotly image export needs Chrome. Install it, or run `plotly_get_chrome` in the backend "
            "environment, then try again."
        )
    return "The chart script failed to render."


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.communicate(timeout=5)
    except Exception:
        pass


def _execute(script: str, workdir: str, out_path: str) -> bytes:
    proc = subprocess.Popen(
        [sys.executable, "-I", "-"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        cwd=workdir,
        env=_child_env(workdir),
        start_new_session=True,
        text=True,
    )
    try:
        _, stderr = proc.communicate(script, timeout=RUN_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        raise RenderError(f"Rendering took longer than {RUN_TIMEOUT_SECONDS:g}s and was stopped.", 504) from None
    finally:
        # Chrome can outlive a clean exit; make sure nothing is left behind.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    if proc.returncode != 0 or not os.path.exists(out_path):
        logger.warning("VIZ RUN FAILED | rc=%s | %s", proc.returncode, (stderr or "")[-800:])
        raise RenderError(_explain_failure(stderr or ""), 502)
    size = os.path.getsize(out_path)
    if size > MAX_PNG_BYTES:
        raise RenderError("The rendered image is too large.", 502)
    with open(out_path, "rb") as fh:
        return fh.read()


def validated_chart(
    *,
    frame: pd.DataFrame,
    dictionary: pd.DataFrame,
    sql: str,
    presentation: dict[str, Any],
):
    """Re-run the SQL and re-validate the requested chart against the real rows.

    Returns ``(chart, data, reshape_lines)``. Raises ``RenderError`` for unsafe SQL, capped results, or a chart
    that cannot be drawn from this result exactly as asked.
    """
    if not _sql_slots.acquire(timeout=5):
        raise RenderError("Too many chart requests at once. Try again in a moment.", 429)
    try:
        execution = run_sandbox_sql(frame, dictionary, sql)
    finally:
        _sql_slots.release()
    if execution.get("status") != "success":
        raise RenderError(f"The query could not be run: {execution.get('error')}")
    if execution.get("truncated"):
        raise RenderError("This result is capped, so a chart would show a partial picture.")

    result = build_success_final_result(
        question="",
        sql=sql,
        tables_used=["patients"],
        execution=execution,
        generation={"answer_title": ""},
    )
    data = result.data
    assert data is not None
    candidate = {k: v for k, v in presentation.items() if k not in {"python_code", "python_code_seaborn"}}
    # A chart of a one-row result whose axes are the reshaped table's columns (see validate.widen_to_long): the same
    # reshape is made here from the query's own result, so the chart is drawn from the same rows the page shows.
    reshape: list[str] = []
    wanted = {candidate.get(key) for key in ("x_axis", "y_axis", "color_series") if candidate.get(key)}
    widened = widen_to_long(data)
    if widened is not None and not wanted <= {column.key for column in data.columns} and wanted <= {c.key for c in widened[0].columns}:
        data, reshape = widened
    built = build_presentations(data=data, candidates=[candidate], title="")
    chart = built[0] if built else None
    if chart is None or chart.type not in CHART_PRESENTATION_TYPES or chart.type != candidate.get("type"):
        raise RenderError("This result cannot be drawn as that chart type.")
    # The validator may repair a sloppy spec; a chart must be exactly what was asked for.
    for key in ("x_axis", "y_axis", "color_series", "lower_bound", "upper_bound"):
        if candidate.get(key) is not None and candidate.get(key) != getattr(chart, key):
            raise RenderError("This result cannot be drawn as that chart type.")
    return chart, data, reshape


def chart_scripts(
    *,
    frame: pd.DataFrame,
    dictionary: pd.DataFrame,
    sql: str,
    presentation: dict[str, Any],
    cohort_file: str,
    fix_steps: list[dict] | None,
) -> dict[str, str | None]:
    """Display scripts (Plotly and seaborn) for one chart type, so the Python tab can follow the chart switcher."""
    chart, data, reshape = validated_chart(frame=frame, dictionary=dictionary, sql=sql, presentation=presentation)
    return build_scripts(chart, data, sql=sql, cohort_file=cohort_file, fix_steps=fix_steps, after_load=reshape)


def render_chart_png(
    *,
    frame: pd.DataFrame,
    dictionary: pd.DataFrame,
    sql: str,
    presentation: dict[str, Any],
    library: str,
) -> bytes:
    """Render a chart to PNG bytes for the given `library` by running a generated script in a restricted child process. The spec and SQL are validated first; raises RenderError for an unknown library, unsafe SQL, a forged spec or a truncated result."""
    if library not in LIBRARIES:
        raise RenderError("Unknown library.")
    chart, data, _ = validated_chart(frame=frame, dictionary=dictionary, sql=sql, presentation=presentation)

    workdir = tempfile.mkdtemp(prefix="sq-run-")
    out_path = os.path.join(workdir, "chart.png")
    try:
        script = build_scripts(chart, data, run_output=out_path)[library]
        if script is None:
            raise RenderError(f"No {library} script is available for this chart.")
        if not _slots.acquire(blocking=False):
            raise RenderError("Another chart is rendering. Try again in a moment.", 429)
        try:
            return _execute(script, workdir, out_path)
        finally:
            _slots.release()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
