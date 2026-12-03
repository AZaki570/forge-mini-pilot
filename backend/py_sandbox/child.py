"""Runtime for the child process that executes user code.

Started by ``runner.py`` as ``python -I -c <bootstrap>`` in a throwaway directory with a minimal
environment. Order of events: read the job, validate again, pre-import the modules the code asks for,
neutralise file-reading and evaluating helpers, lower the resource limits, install an audit hook, and
only then run the user's code with a restricted ``__builtins__``.

Everything here is best effort inside one Python process. It is not an OS-level sandbox; see the
notes in ``runner.py``.
"""
from __future__ import annotations

import builtins
import importlib
import json
import math
import os
import pickle
import re
import struct
import sys
import time

from .policy import ALLOWED_MODULES, attr_banned, import_allowed
from .validator import PythonValidationError, validate

ALL_LAYERS = frozenset({"static", "builtins", "neutralize", "rlimit", "audit"})
USER_FILE = "<user>"
MAX_FRAME = 16 * 1024 * 1024

_SAFE_BUILTIN_NAMES = (
    "abs all any ascii bin bool bytes callable chr complex dict divmod enumerate filter float format "
    "frozenset hash hex int isinstance issubclass iter len list map max min next oct ord pow range repr "
    "reversed round set slice sorted str sum tuple zip "
    "ArithmeticError AssertionError AttributeError Exception IndexError KeyError LookupError NameError "
    "NotImplementedError OverflowError RuntimeError StopIteration TypeError ValueError ZeroDivisionError "
    "UnicodeError True False None NotImplemented Ellipsis"
).split()


# --------------------------------------------------------------------------------------- protocol
class Channel:
    """Length-prefixed JSON frames over two inherited pipes (child -> parent, parent -> child)."""

    def __init__(self, wfd: int, rfd: int):
        self._w = wfd
        self._r = rfd

    def send(self, obj: dict) -> None:
        """Write one length-prefixed JSON frame to the parent. Raises ValueError when the frame is larger than MAX_FRAME."""
        data = json.dumps(obj, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(data) > MAX_FRAME:
            raise ValueError("result is too large")
        view = memoryview(struct.pack(">I", len(data)) + data)
        while view:
            view = view[os.write(self._w, view) :]

    def _read_exact(self, n: int) -> bytes:
        chunks = []
        while n:
            chunk = os.read(self._r, min(n, 1 << 20))
            if not chunk:
                raise EOFError("the server closed the channel")
            chunks.append(chunk)
            n -= len(chunk)
        return b"".join(chunks)

    def request(self, obj: dict) -> dict:
        """Send a frame and wait for the parent's reply frame (the parent serves the dataset to the child this way)."""
        self.send(obj)
        (size,) = struct.unpack(">I", self._read_exact(4))
        if size > MAX_FRAME:
            raise ValueError("response is too large")
        return json.loads(self._read_exact(size))


class Sink:
    """Captured stdout. Keeps the first ``cap`` characters and flags the rest as truncated."""

    def __init__(self, cap: int):
        self.cap = cap
        self.parts: list[str] = []
        self.size = 0
        self.seen = 0
        self.truncated = False
        self.encoding = "utf-8"

    def write(self, text) -> int:
        """Capture printed text up to the cap; the excess is dropped and `truncated` set. Raises once far more than the cap has been printed, which stops a print loop."""
        text = str(text)
        self.seen += len(text)
        if self.seen > self.cap * 8:
            raise RuntimeError("output limit exceeded")
        room = self.cap - self.size
        if len(text) > room:
            self.truncated = True
            text = text[: max(room, 0)]
        self.parts.append(text)
        self.size += len(text)
        return len(text)

    def flush(self) -> None:
        """No-op (output is held in memory)."""
        pass

    def isatty(self) -> bool:
        """Always False."""
        return False

    def value(self) -> str:
        """The captured stdout, cut to the byte cap."""
        return "".join(self.parts).encode("utf-8", "replace")[: self.cap].decode("utf-8", "ignore")


class Discard:
    """A stdout/stderr replacement that throws everything away (used for stderr)."""
    encoding = "utf-8"

    def write(self, text) -> int:
        """Accept and drop the text."""
        return len(str(text))

    def flush(self) -> None:
        """No-op."""
        pass

    def isatty(self) -> bool:
        """Always False."""
        return False


# --------------------------------------------------------------------------------------- limits
def apply_limits(limits: dict) -> None:
    """Lower this process's resource limits (core dumps off, CPU time, address space on Linux only, file size, open files, process count) from the job's `limits`. A limit the platform does not support is skipped; the server's own watchdogs cover it."""
    import resource
    import signal

    def put(which, soft, hard=None):
        try:
            resource.setrlimit(which, (soft, soft if hard is None else hard))
        except (ValueError, OSError):
            pass  # e.g. RLIMIT_AS is not enforced on macOS; the server's memory watchdog covers that

    put(resource.RLIMIT_CORE, 0)
    cpu = int(limits.get("cpu_seconds", 15))
    used = int(time.process_time()) + 1
    put(resource.RLIMIT_CPU, used + cpu, used + cpu + 1)
    if sys.platform.startswith("linux"):
        put(resource.RLIMIT_AS, int(limits.get("address_space_bytes", 3 << 30)))
    try:
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    except (ValueError, OSError):
        pass
    put(resource.RLIMIT_FSIZE, 0)
    put(resource.RLIMIT_NOFILE, int(limits.get("open_files", 64)))
    put(resource.RLIMIT_NPROC, int(limits.get("processes", 0)))


# --------------------------------------------------------------------------------------- audit hook
_DENY_PREFIXES = (
    "socket.", "subprocess.", "ctypes.", "shutil.", "tempfile.", "pty.", "fcntl.", "resource.", "sqlite3.",
    "urllib.", "http.client.", "ftplib.", "smtplib.", "telnetlib.", "imaplib.", "poplib.", "nntplib.",
    "webbrowser.", "winreg.", "msvcrt.", "mmap.", "code.", "signal.", "gc.", "cpython.", "ssl.",
    "os.", "sys.addaudithook", "sys.settrace", "sys.setprofile", "sys.monitoring", "pickle.find_class",
    "syslog.", "readline.", "zipimport.",
)  # fmt: skip
# Modules that must not be loaded for the first time once user code is running (their primitives are
# not all audited, e.g. ``_posixsubprocess.fork_exec``). Modules already loaded are unaffected.
_DENY_IMPORTS = frozenset(
    {
        "subprocess", "_posixsubprocess", "ctypes", "_ctypes", "socket", "_socket", "ssl", "_ssl", "pty",
        "multiprocessing", "http.client", "urllib.request", "ftplib", "smtplib", "sqlite3", "_sqlite3",
        "webbrowser", "pdb", "bdb", "cProfile", "profile", "trace", "runpy", "asyncio", "telnetlib",
    }
)  # fmt: skip
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def read_roots() -> tuple[str, ...]:
    """Directories user-reachable code may read: the Python installation, packages, font dirs, mpl cache."""
    import sysconfig

    roots = set()
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        value = sysconfig.get_paths().get(key)
        if value:
            roots.add(value)
    roots.update(p for p in sys.path if p and os.path.isdir(p))
    for extra in (os.environ.get("MPLCONFIGDIR"), "/System/Library/Fonts", "/Library/Fonts", "/usr/share/fonts"):
        if extra:
            roots.add(extra)
    real = {os.path.realpath(p) for p in roots}
    return tuple(sorted(r.rstrip(os.sep) + os.sep for r in real if r not in ("/", "")))


def install_audit_hook(roots: tuple[str, ...]) -> None:
    """Install a sys.audit hook that refuses file access outside the allowed `roots`, writes, process creation, networking and the denied imports. Once installed it cannot be removed from user code."""
    realpath = os.path.realpath
    fspath = os.fspath
    deny = _DENY_PREFIXES
    write_flags = _WRITE_FLAGS
    deny_imports = _DENY_IMPORTS
    sep = os.sep

    def under_roots(path) -> bool:
        if isinstance(path, int):
            return False
        try:
            text = realpath(path if isinstance(path, (str, bytes)) else fspath(path))
            if isinstance(text, bytes):
                text = text.decode("utf-8", "surrogateescape")
        except Exception:
            return False
        return (text + sep).startswith(roots)

    def hook(event: str, args) -> None:
        if event == "open":
            path, mode, flags = args
            writing = (isinstance(mode, str) and any(c in mode for c in "wxa+")) or (
                isinstance(flags, int) and bool(flags & write_flags)
            )
            if writing or not under_roots(path):
                raise PermissionError("blocked: file access is not available")
            return
        if event in ("os.listdir", "os.scandir"):
            if not under_roots(args[0] if args and args[0] is not None else ""):
                raise PermissionError("blocked: file access is not available")
            return
        if event == "import":
            if args[0] in deny_imports:
                raise PermissionError(f"blocked: import of {args[0]} is not available")
            return
        if event.startswith(deny):
            raise PermissionError(f"blocked: {event} is not available")

    sys.addaudithook(hook)


# --------------------------------------------------------------------------------------- neutralise
def neutralize(modules: dict) -> None:
    """Replace file-reading and expression-evaluating helpers with stubs, whichever way user code reaches them
    (``df.agg("eval", ...)`` dispatches by string, so hiding the attribute name statically is not enough)."""

    def blocked(*_a, **_k):
        raise PermissionError("blocked: this function is not available")

    pd = modules["pandas"]
    np = modules["numpy"]
    for name in dir(pd):
        if name.startswith("read_") or name == "eval":
            setattr(pd, name, blocked)
    for cls in (pd.DataFrame, pd.Series):
        for name in (
            "eval", "query", "to_csv", "to_pickle", "to_sql", "to_hdf", "to_excel", "to_parquet", "to_feather",
            "to_orc", "to_stata", "to_xml", "to_latex", "to_clipboard", "to_gbq",
        ):  # fmt: skip
            if hasattr(cls, name):
                setattr(cls, name, blocked)
    for name in ("load", "save", "savez", "savez_compressed", "savetxt", "loadtxt", "genfromtxt", "fromfile", "memmap", "fromregex"):
        if hasattr(np, name):
            setattr(np, name, blocked)
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is not None:
        for name in ("savefig", "imsave", "imread", "switch_backend"):
            setattr(plt, name, blocked)
        plt.show = lambda *a, **k: None
    base = sys.modules.get("plotly.basedatatypes")
    if base is not None:
        base.BaseFigure.show = lambda self, *a, **k: None
        for name in ("write_html", "write_image", "write_json", "to_image"):
            if hasattr(base.BaseFigure, name):
                setattr(base.BaseFigure, name, blocked)
    mpl_figure = sys.modules.get("matplotlib.figure")
    if mpl_figure is not None:
        mpl_figure.Figure.savefig = blocked  # the harness renders figures itself, below, before this is swapped
    seaborn = sys.modules.get("seaborn")
    if seaborn is not None:
        for name in ("load_dataset", "get_dataset_names", "get_data_home"):
            if hasattr(seaborn, name):
                setattr(seaborn, name, blocked)


# --------------------------------------------------------------------------------------- output
_PATH = re.compile(
    r"/(?:Users|home|private|var|tmp|opt|usr|etc|root|proc|System|Library|Applications|mnt|srv|nix|Volumes)/[^\s'\"),:]*"
)


def scrub(text: str) -> str:
    """Replace server paths in an error message with <server>/<path> and cap it at 600 characters, so errors reveal nothing about the machine."""
    prefixes = {sys.prefix, sys.base_prefix, sys.exec_prefix, os.getcwd(), os.environ.get("HOME", "")}
    for prefix in sorted(prefixes, key=len, reverse=True):
        if prefix and len(prefix) > 3:
            text = text.replace(prefix, "<server>")
    text = _PATH.sub("<path>", text)
    return text if len(text) <= 600 else text[:600] + "..."


def describe_error(exc: BaseException) -> tuple[str, int | None]:
    """(message, line) for an exception: a scrubbed `Type: message` and the line number inside the user's code, if any."""
    line = None
    tb = exc.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == USER_FILE:
            line = tb.tb_lineno
        tb = tb.tb_next
    if isinstance(exc, SyntaxError) and exc.filename == USER_FILE and exc.lineno:
        line = exc.lineno
    message = str(exc).strip()
    name = type(exc).__name__
    return scrub(f"{name}: {message}" if message else name), line


def json_value(value):
    """Mirror of ``sql_agent.tools.execution._serialize_value`` that always yields JSON primitives.

    The server runs the real serializer over the result again; a test keeps the two in step.
    """
    import datetime as _dt
    import decimal

    import numpy as np
    import pandas as pd

    if value is None or value is pd.NaT:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value) if value.is_finite() else None
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (int, str)):
        return value
    if isinstance(value, dict):
        return {str(k): json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [json_value(v) for v in value]
    if isinstance(value, pd.Timedelta):
        return str(value)
    if isinstance(value, np.generic):
        return json_value(value.item())
    if isinstance(value, np.ndarray):
        return json_value(value.tolist())
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def as_frame(value):
    """Coerce a result (DataFrame, Series, ndarray, list, dict or a single value) into a DataFrame; any other type raises TypeError. A non-trivial index becomes columns."""
    import numpy as np
    import pandas as pd

    if isinstance(value, pd.DataFrame):
        frame = value
    elif isinstance(value, pd.Series):
        frame = value.to_frame(name=value.name if value.name is not None else "value")
    elif isinstance(value, np.ndarray) and value.ndim in (1, 2):
        frame = pd.DataFrame(value) if value.ndim == 2 else pd.DataFrame({"value": value})
    elif isinstance(value, (list, tuple)):
        if value and all(isinstance(v, dict) for v in value):
            frame = pd.DataFrame(list(value))
        else:
            frame = pd.DataFrame({"value": list(value)})
    elif isinstance(value, dict):
        frame = pd.DataFrame(list(value.items()), columns=["key", "value"])
    elif value is None or isinstance(value, (int, float, str, bool, np.generic)) or hasattr(value, "isoformat"):
        frame = pd.DataFrame({"result": [value]})
    else:
        raise TypeError("result must be a DataFrame, Series, list, dict or a single value")
    if not isinstance(frame.index, pd.RangeIndex) or any(n is not None for n in frame.index.names):
        frame = frame.reset_index()
    return frame


def table_payload(value, max_rows: int, max_cols: int) -> dict:
    """Turn a result into the JSON table sent to the client: unique string column names, values as strings, cut to max_rows x max_cols, with the true totals so truncation is visible."""
    frame = as_frame(value)
    names, seen = [], {}
    for col in frame.columns:
        name = " / ".join(map(str, col)) if isinstance(col, tuple) else str(col)
        seen[name] = seen.get(name, 0) + 1
        names.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
    total_cols = len(names)
    names = names[:max_cols]
    total_rows = int(len(frame))
    head = frame.iloc[:max_rows, :max_cols]
    rows = [{n: json_value(v) for n, v in zip(names, row)} for row in head.itertuples(index=False, name=None)]
    return {
        "columns": names,
        "rows": rows,
        "total_rows": total_rows,
        "truncated": total_rows > max_rows,
        "columns_truncated": total_cols > max_cols,
    }


def figure_payload(user_globals: dict, max_png: int, savefig) -> dict:
    """A Plotly figure is returned as JSON (the server renders it); a Matplotlib figure as a PNG."""
    import base64
    import io

    fig = user_globals.get("fig")
    if fig is not None and hasattr(fig, "to_plotly_json"):
        return {"plotly": fig.to_json()}
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is None:
        return {}
    from matplotlib.figure import Figure

    target = None
    for candidate in (fig, user_globals.get("ax")):
        for attr in (None, "figure", "fig"):
            obj = candidate if attr is None else getattr(candidate, attr, None)
            if isinstance(obj, Figure):
                target = obj
                break
        if target is not None:
            break
    if target is None and plt.get_fignums():
        target = plt.figure(plt.get_fignums()[-1])
    if target is None:
        return {}
    width, height = target.get_size_inches()
    if width > 40 or height > 40:
        raise ValueError("figure is too large (limit 40 x 40 inches)")
    buffer = io.BytesIO()
    savefig(target, buffer, format="png", dpi=100, bbox_inches="tight")
    data = buffer.getvalue()
    if len(data) > max_png:
        raise ValueError("the image is too large")
    return {"png_b64": base64.b64encode(data).decode("ascii")}


# --------------------------------------------------------------------------------------- main
def _safe_builtins(sink: Sink, layers: frozenset) -> dict:
    if "builtins" not in layers:
        return dict(vars(builtins))  # test-only: show the other layers hold without this one
    real_import = builtins.__import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        names = tuple(fromlist or ())
        if level or not isinstance(name, str) or not import_allowed(name, names) or "*" in names:
            raise ImportError(f"import of '{name}' is not allowed")
        if any(attr_banned(n) for n in names):
            raise ImportError(f"import from '{name}' is not allowed")
        return real_import(name, None, None, fromlist, 0)

    def user_print(*args, sep=" ", end="\n", file=None, flush=False):
        if file is not None:
            raise TypeError("print() cannot write to a file")
        sep = " " if sep is None else sep
        end = "\n" if end is None else end
        if not isinstance(sep, str) or not isinstance(end, str):
            raise TypeError("sep and end must be strings")
        sink.write(sep.join(map(str, args)) + end)

    namespace = {name: getattr(builtins, name) for name in _SAFE_BUILTIN_NAMES}
    namespace["print"] = user_print
    namespace["__import__"] = guarded_import
    return namespace


def main(argv: list[str]) -> None:
    """Child entry point: read the job the server wrote (and delete it), pre-load the imports, apply the enabled layers (static check, neutralize, rlimit, audit hook), execute the user's code with restricted builtins, and send the outcome frame back. Always ends with a `done` frame, even on failure."""
    job_path, wfd, rfd = argv[0], int(argv[1]), int(argv[2])
    chan = Channel(wfd, rfd)
    with open(job_path, "rb") as fh:
        job = pickle.load(fh)  # written by the server a moment ago; never read from the client
    os.unlink(job_path)

    layers = frozenset(job.get("layers") or ALL_LAYERS)
    limits = job["limits"]
    code = job["code"]
    sink = Sink(int(limits["stdout_bytes"]))
    done: dict = {"t": "done", "ok": False, "stage": "execution", "error": "The run did not finish.", "line": None}
    user_globals: dict = {}
    try:
        if "static" in layers:
            try:
                imports = validate(code).imports
            except PythonValidationError as exc:
                chan.send({"t": "done", "ok": False, "stage": "validation", "error": exc.message, "line": exc.line, "stdout": ""})
                os._exit(0)
        else:
            imports = {m for m in ALLOWED_MODULES if re.search(r"\b%s\b" % re.escape(m.split(".")[0]), code)}

        import warnings

        warnings.simplefilter("ignore")
        modules = {name: importlib.import_module(name) for name in ("pandas", "numpy")}
        for name in sorted(imports):
            importlib.import_module(name)
        for name in ("matplotlib.figure", "plotly.basedatatypes"):
            if name.split(".")[0] in sys.modules:
                importlib.import_module(name)
        original_savefig = None
        if "matplotlib.pyplot" in sys.modules:
            import io as _io

            plt = sys.modules["matplotlib.pyplot"]
            from matplotlib.figure import Figure

            original_savefig = Figure.savefig
            warm = plt.figure()
            warm.add_subplot().plot([0, 1])
            original_savefig(warm, _io.BytesIO(), format="png")  # loads fonts before reads are restricted
            plt.close(warm)
        patients, dictionary = job["patients"], job["dictionary"]
        roots = read_roots()
        sys.stdout = sink
        sys.stderr = Discard()

        calls = {"n": 0}

        def sql(query):
            """Run read-only SQL on the mounted data through the server's validated path; returns a DataFrame."""
            if not isinstance(query, str):
                raise TypeError("sql() takes a SQL string")
            calls["n"] += 1
            if calls["n"] > int(limits["max_sql_calls"]):
                raise RuntimeError(f"sql() can be called at most {limits['max_sql_calls']} times per run")
            reply = chan.request({"t": "sql", "sql": query})
            if not reply.get("ok"):
                raise ValueError(str(reply.get("error") or "the query failed"))
            if reply.get("truncated"):
                raise ValueError(f"sql() returns at most {limits['max_rows']} rows; add a LIMIT or aggregate")
            return modules["pandas"].DataFrame(reply["rows"], columns=reply["columns"])

        user_globals = {
            "__builtins__": _safe_builtins(sink, layers),
            "__name__": "user",
            "patients": patients,
            "dictionary": dictionary,
            "sql": sql,
        }
        if "neutralize" in layers:
            neutralize(modules)
        if "rlimit" in layers:
            apply_limits(limits)
        if "audit" in layers:
            install_audit_hook(roots)

        try:
            compiled = compile(code, USER_FILE, "exec", dont_inherit=True)
            exec(compiled, user_globals)  # noqa: S102 - the point of this module
            error = None
        except BaseException as exc:  # noqa: BLE001 - report everything, never crash the protocol
            error = describe_error(exc)
        if error is not None:
            done = {"t": "done", "ok": False, "stage": "execution", "error": error[0], "line": error[1]}
        else:
            try:
                done = {"t": "done", "ok": True}
                if user_globals.get("result") is not None:
                    done["table"] = table_payload(user_globals["result"], int(limits["max_rows"]), int(limits["max_columns"]))
                done.update(figure_payload(user_globals, int(limits["max_image_bytes"]), original_savefig))
            except BaseException as exc:  # noqa: BLE001
                message, _ = describe_error(exc)
                done = {"t": "done", "ok": False, "stage": "execution", "error": f"Could not return the output. {message}", "line": None}
    except BaseException as exc:  # noqa: BLE001
        os.write(2, f"child failure: {type(exc).__name__}: {exc}\n".encode("utf-8", "replace"))
        done = {"t": "done", "ok": False, "stage": "execution", "error": "The Python sandbox could not start this run.", "line": None}
    done["stdout"] = sink.value()
    done["stdout_truncated"] = sink.truncated
    try:
        chan.send(done)
    except BaseException:  # noqa: BLE001
        chan.send({"t": "done", "ok": False, "stage": "execution", "error": "The result was too large to return.", "line": None, "stdout": ""})
    os._exit(0)
