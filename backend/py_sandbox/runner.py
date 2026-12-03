"""Run human-written Python against one mounted dataset, in a separate restricted process.

Layers, outermost first. None of them is an OS-level sandbox.

1. Feature flag and a 2-slot semaphore (429 when busy).
2. Static validation (``validator.py``): import allow-list, no dunder or introspection attributes, no
   evaluators, no IO helpers, size and depth caps. Repeated inside the child.
3. A separate process (``python -I``, own session and process group, minimal environment without API
   keys, throwaway working directory) that is killed as a group on timeout or when it grows past a
   memory cap. The server polls the child's resident memory because ``RLIMIT_AS`` is not enforced on macOS.
4. In the child (``child.py``): restricted ``__builtins__`` and a guarded ``__import__``, file-reading
   and ``eval``-like pandas/NumPy helpers replaced by stubs, ``resource`` limits (CPU, address space
   where the OS enforces it, file size 0, open files, processes), and a ``sys.addaudithook`` hook that
   refuses writes, reads outside the Python installation and font directories, sockets, subprocesses,
   ``ctypes``, ``os.*`` and similar events.
5. Data access: ``patients`` and ``dictionary`` are per-run copies. ``sql()`` is an RPC to this
   process, which runs the same validated read-only DuckDB path as the SQL tab. Plotly figures come
   back as JSON, which is checked (no remote URLs or map tiles) and sent to the browser to be drawn there.

What is NOT covered (see securequery/README.md): audit hooks and in-process restrictions are not a
security boundary. An unknown CPython, pandas, NumPy or Matplotlib trick that reaches native code or
bypasses the checks would run with this server's OS privileges. There is no filesystem or network jail
(reads of the Python installation and a few metadata calls such as ``os.stat`` remain possible), and
memory is capped by polling rather than by the kernel on macOS. Treat the feature as suitable for
synthetic or low-risk data unless an OS-level sandbox (container, seccomp, separate unprivileged
user) is added around the child.
"""
from __future__ import annotations

import json
import os
import pickle
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from sql_agent.config import logger
from sql_agent.tools.execution import MAX_RESULT_ROWS, _serialize_value, run_sandbox_sql

from .child import ALL_LAYERS, MAX_FRAME
from .policy import ALLOWED_MODULES, MAX_SOURCE_BYTES, PROVIDED_NAMES
from .validator import PythonValidationError, validate

MAX_PNG_BYTES = 8 * 1024 * 1024
MAX_FIGURE_BYTES = 4 * 1024 * 1024  # a Plotly figure sent to the browser as JSON


def _font_cache_dir() -> str:
    """matplotlib's font cache is slow to build (~20s) and holds nothing sensitive, so keep it between runs."""
    path = os.path.join(tempfile.gettempdir(), "securequery-mpl-cache")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def warm_up() -> None:
    """Build matplotlib's font cache once, in the background, so the first image run isn't ~30s."""
    try:
        subprocess.run(
            [sys.executable, "-I", "-c", "import matplotlib.pyplot, seaborn"],
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tempfile.gettempdir(),
                 "MPLCONFIGDIR": _font_cache_dir(), "MPLBACKEND": "Agg", "LANG": "C.UTF-8"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=180,
            start_new_session=True,
        )
    except Exception:
        pass


FLAG_ENV = "SECUREQUERY_PYTHON_SANDBOX"
BACKEND_ROOT = str(Path(__file__).resolve().parents[1])

DEFAULT_LIMITS: dict[str, Any] = {
    "wall_seconds": 20.0,        # whole run, including interpreter start and imports
    "cpu_seconds": 15,           # RLIMIT_CPU for the user's code
    "memory_mb": 1536,           # resident-set cap, polled by the server
    "address_space_bytes": 3 << 30,  # RLIMIT_AS where the OS enforces it (Linux)
    "open_files": 64,
    "processes": 0,
    "stdout_bytes": 64 * 1024,
    "max_rows": MAX_RESULT_ROWS,
    "max_columns": 100,
    "max_image_bytes": MAX_PNG_BYTES,
    "max_sql_calls": 50,
}
_SLOTS = threading.BoundedSemaphore(2)
_BOOT = (
    "import sys; sys.path.insert(0, sys.argv[1]); from py_sandbox import child; "
    "sys.path.remove(sys.argv[1]); child.main(sys.argv[2:])"
)


class PythonBusy(Exception):
    """Both run slots are taken."""


class _Failed(Exception):
    def __init__(self, message: str, stage: str = "execution"):
        super().__init__(message)
        self.message = message
        self.stage = stage


def python_sandbox_enabled() -> bool:
    """True unless the feature flag (FLAG_ENV) is set to 0, false, no, off or disabled; on by default."""
    return os.environ.get(FLAG_ENV, "1").strip().lower() not in {"0", "false", "no", "off", "disabled"}


def sandbox_info() -> dict[str, Any]:
    """What the client may show about the sandbox: whether it is on, the allowed modules and provided names, and the limits."""
    return {
        "enabled": python_sandbox_enabled(),
        "allowed_modules": list(ALLOWED_MODULES),
        "provided_names": list(PROVIDED_NAMES),
        "limits": {
            "timeout_seconds": DEFAULT_LIMITS["wall_seconds"],
            "max_source_bytes": MAX_SOURCE_BYTES,
            "max_rows": DEFAULT_LIMITS["max_rows"],
            "max_columns": DEFAULT_LIMITS["max_columns"],
            "stdout_bytes": DEFAULT_LIMITS["stdout_bytes"],
            "max_image_bytes": DEFAULT_LIMITS["max_image_bytes"],
            "max_sql_calls": DEFAULT_LIMITS["max_sql_calls"],
        },
    }


# ------------------------------------------------------------------------------------ child process
def _user_env(workdir: str) -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": workdir,
        "TMPDIR": workdir,
        "MPLCONFIGDIR": _font_cache_dir(),
        "MPLBACKEND": "Agg",
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "VECLIB_MAXIMUM_THREADS": "1",
    }


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _rss_mb(pid: int) -> float:
    try:
        out = subprocess.run(
            ["/bin/ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=2
        ).stdout.strip()
        return int(out) / 1024 if out else 0.0
    except Exception:
        return 0.0


def _write_all(fd: int, data: bytes, deadline: float) -> None:
    view = memoryview(data)
    while view:
        if time.monotonic() > deadline:
            raise _Failed("The run took too long and was stopped.", "limit")
        _, writable, _ = select.select([], [fd], [], 0.25)
        if writable:
            try:
                view = view[os.write(fd, view) :]
            except BlockingIOError:
                continue
            except (BrokenPipeError, OSError):
                return


def _answer_sql(frame, dictionary, sql_text: str) -> dict:
    try:
        result = run_sandbox_sql(frame, dictionary, sql_text)
    except Exception as exc:  # noqa: BLE001
        logger.warning("PY SANDBOX sql() failed | %s", type(exc).__name__)
        return {"ok": False, "error": "The query could not be run."}
    if result.get("status") != "success":
        return {"ok": False, "error": str(result.get("error") or "The query failed.")}
    return {
        "ok": True,
        "columns": result["columns"],
        "rows": result["rows"],
        "truncated": bool(result.get("truncated")),
    }


def _drain(stream, sink: list[bytes]) -> None:
    try:
        while True:
            chunk = stream.read(4096)
            if not chunk:
                return
            sink.append(chunk)
            if sum(map(len, sink)) > 8192:
                del sink[0]
    except Exception:
        pass


def _supervise(proc, req_r: int, resp_w: int, deadline: float, limits: dict, frame, dictionary) -> dict:
    """Read the child's frames until it reports ``done``. Serves ``sql`` requests; enforces wall clock and memory."""
    buf = bytearray()
    next_rss = 0.0
    while True:
        now = time.monotonic()
        if now >= deadline:
            _kill_group(proc)
            raise _Failed(f"The run took longer than {limits['wall_seconds']:g}s and was stopped.", "limit")
        if now >= next_rss:
            next_rss = now + 0.4
            if _rss_mb(proc.pid) > limits["memory_mb"]:
                _kill_group(proc)
                raise _Failed(f"The run used more than {limits['memory_mb']} MB of memory and was stopped.", "limit")
        ready, _, _ = select.select([req_r], [], [], min(0.2, max(deadline - now, 0.01)))
        if ready:
            chunk = os.read(req_r, 1 << 20)
            if not chunk:
                break
            buf += chunk
        while len(buf) >= 4:
            (size,) = struct.unpack(">I", bytes(buf[:4]))
            if size > MAX_FRAME:
                _kill_group(proc)
                raise _Failed("The run produced too much output and was stopped.", "limit")
            if len(buf) < 4 + size:
                break
            try:
                message = json.loads(bytes(buf[4 : 4 + size]))
            except ValueError:
                _kill_group(proc)
                raise _Failed("The Python sandbox returned an unreadable result.") from None
            del buf[: 4 + size]
            if message.get("t") == "done":
                return message
            if message.get("t") == "sql" and isinstance(message.get("sql"), str):
                reply = json.dumps(_answer_sql(frame, dictionary, message["sql"]), allow_nan=False).encode()
                if len(reply) > MAX_FRAME:
                    reply = json.dumps({"ok": False, "error": "The query result is too large."}).encode()
                _write_all(resp_w, struct.pack(">I", len(reply)) + reply, deadline)
        if not ready and proc.poll() is not None:
            break
    try:
        code = proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        code = proc.wait()
    reasons = {
        signal.SIGXCPU: f"The run used more than {limits['cpu_seconds']}s of CPU time and was stopped.",
        signal.SIGKILL: "The run was stopped (resource limit).",
        signal.SIGSEGV: "The Python process crashed.",
        signal.SIGABRT: "The run ran out of memory or aborted.",
        signal.SIGBUS: "The Python process crashed.",
    }
    message = reasons.get(-code) if code < 0 else None
    if message is None and code == 0:
        message = "The Python process ended without a result."
    raise _Failed(message or "The Python process stopped unexpectedly.", "limit")


# ------------------------------------------------------------------------------------ plotly render
_URL = re.compile(r"^\s*(?:[a-z][a-z0-9+.-]*:)?//|^\s*(?:https?|ftp|file|ws|wss|mapbox|gopher|jar):", re.I)
_MAP_TRACES = {
    "scattergeo", "choropleth", "scattermapbox", "choroplethmapbox", "densitymapbox",
    "scattermap", "choroplethmap", "densitymap",
}  # fmt: skip
_MAP_LAYOUT = re.compile(r"^(geo|mapbox|map)\d*$")


def check_plotly_json(text: str) -> None:
    """The figure is data chosen by the user and rendered by Chrome: refuse anything that makes it fetch."""
    try:
        spec = json.loads(text)
    except ValueError:
        raise _Failed("The figure could not be read.") from None
    if not isinstance(spec, dict):
        raise _Failed("The figure could not be read.")
    for trace in spec.get("data") or []:
        if isinstance(trace, dict) and trace.get("type") in _MAP_TRACES:
            raise _Failed("Map and geo charts are not available.")
    layout = spec.get("layout")
    if isinstance(layout, dict) and any(_MAP_LAYOUT.match(key) for key in layout):
        raise _Failed("Map and geo charts are not available.")
    stack: list[Any] = [spec]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            if _URL.match(node):
                raise _Failed("Figures cannot reference remote or local URLs.")
        elif isinstance(node, dict):
            stack.extend(node.keys())
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)


def _plotly_figure(figure_json: str) -> dict[str, Any]:
    """The checked figure as plain data. The browser draws it with Plotly; the server needs no browser engine."""
    check_plotly_json(figure_json)
    if len(figure_json) > MAX_FIGURE_BYTES:
        raise _Failed("The figure is too large.")
    spec = json.loads(figure_json)
    if not isinstance(spec, dict):
        raise _Failed("The figure could not be read.")
    return {"data": spec.get("data") or [], "layout": spec.get("layout") or {}}


# ------------------------------------------------------------------------------------ entry point
def _finish(message: dict, workdir: str, limits: dict) -> dict:
    out: dict[str, Any] = {
        "status": "success" if message.get("ok") else "error",
        "stage": None if message.get("ok") else message.get("stage", "execution"),
        "error": None if message.get("ok") else message.get("error"),
        "line": message.get("line"),
        "stdout": message.get("stdout", ""),
        "stdout_truncated": bool(message.get("stdout_truncated")),
        "columns": [],
        "rows": [],
        "row_count": 0,
        "total_rows": 0,
        "truncated": False,
        "columns_truncated": False,
        "image": None,
        "figure": None,
        "image_error": None,
    }
    table = message.get("table")
    if message.get("ok") and isinstance(table, dict):
        rows = [{k: _serialize_value(v) for k, v in row.items()} for row in table["rows"][: limits["max_rows"]]]
        out.update(
            columns=[str(c) for c in table["columns"]],
            rows=rows,
            row_count=len(rows),
            total_rows=int(table.get("total_rows", len(rows))),
            truncated=bool(table.get("truncated")),
            columns_truncated=bool(table.get("columns_truncated")),
        )
    if message.get("ok"):
        if isinstance(message.get("png_b64"), str):
            if len(message["png_b64"]) * 3 // 4 > limits["max_image_bytes"]:
                out["image_error"] = "The image is too large."
            else:
                out["image"] = "data:image/png;base64," + message["png_b64"]
        elif isinstance(message.get("plotly"), str):
            try:
                out["figure"] = _plotly_figure(message["plotly"])
            except _Failed as exc:
                out["image_error"] = exc.message
    return out


def run_python(
    frame,
    dictionary,
    code: str,
    *,
    overrides: dict[str, Any] | None = None,
    _layers: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Run ``code`` and return a response dict. Raises ``PythonBusy`` when both slots are taken.

    ``overrides`` replaces entries of ``DEFAULT_LIMITS`` and ``_layers`` switches layers off; both exist
    for tests (so each layer can be shown to hold on its own) and are never set from a request.
    """
    started = time.monotonic()
    limits = {**DEFAULT_LIMITS, **(overrides or {})}
    layers = frozenset(_layers or ALL_LAYERS)

    def error(stage: str, message: str, line: int | None = None) -> dict[str, Any]:
        return {
            "status": "error", "stage": stage, "error": message, "line": line, "stdout": "",
            "stdout_truncated": False, "columns": [], "rows": [], "row_count": 0, "total_rows": 0,
            "truncated": False, "columns_truncated": False, "image": None, "figure": None, "image_error": None,
            "elapsed_ms": round((time.monotonic() - started) * 1000),
        }  # fmt: skip

    try:
        validate(code)
    except PythonValidationError as exc:
        if "static" in layers:
            return error("validation", exc.message, exc.line)
    if not _SLOTS.acquire(blocking=False):
        raise PythonBusy("Another Python run is in progress. Try again in a moment.")
    workdir = tempfile.mkdtemp(prefix="sq-py-")
    proc: subprocess.Popen | None = None
    fds: list[int] = []
    try:
        job_path = os.path.join(workdir, "job.pkl")
        with open(job_path, "wb") as fh:
            pickle.dump(
                {"code": code, "patients": frame, "dictionary": dictionary, "limits": limits, "layers": sorted(layers)},
                fh,
                protocol=pickle.HIGHEST_PROTOCOL,
            )
        req_r, req_w = os.pipe()
        resp_r, resp_w = os.pipe()
        fds = [req_r, resp_w]
        proc = subprocess.Popen(
            [sys.executable, "-I", "-c", _BOOT, BACKEND_ROOT, job_path, str(req_w), str(resp_r)],
            pass_fds=(req_w, resp_r),
            cwd=workdir,
            env=_user_env(workdir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        os.close(req_w)
        os.close(resp_r)
        os.set_blocking(resp_w, False)
        stderr_tail: list[bytes] = []
        threading.Thread(target=_drain, args=(proc.stderr, stderr_tail), daemon=True).start()
        try:
            message = _supervise(proc, req_r, resp_w, started + limits["wall_seconds"], limits, frame, dictionary)
        except _Failed as exc:
            return error(exc.stage, exc.message)
        finally:
            _kill_group(proc)
            tail = b"".join(stderr_tail).decode("utf-8", "replace").strip()
            if tail:
                logger.warning("PY SANDBOX child stderr | %s", tail[-600:])
        result = _finish(message, workdir, limits)
        result["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        return result
    finally:
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass
        if proc is not None:
            try:
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(workdir, ignore_errors=True)
        _SLOTS.release()
