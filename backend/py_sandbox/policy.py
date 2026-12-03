"""What user code may import and touch. Shared by the static validator (server) and the child runtime.

This is a policy for a convenience feature, not an OS-level sandbox. See ``runner.py`` for the layers
and for what they do not cover.
"""
from __future__ import annotations

# THE allow-list. Edit here only: the validator, the child's guarded ``__import__``, the preloader
# and the ``GET /v1/python/info`` response (and so the UI) all read this one tuple.
ALLOWED_MODULES: tuple[str, ...] = (
    "pandas",
    "numpy",
    "math",
    "statistics",
    "datetime",
    "json",
    "re",
    "collections",
    "itertools",
    "functools",
    "scipy.stats",
    "plotly.express",
    "plotly.graph_objects",
    "seaborn",
    "matplotlib.pyplot",
)

# Names that exist in user scope before the code runs.
PROVIDED_NAMES: tuple[str, ...] = ("patients", "dictionary", "sql", "result", "fig")

MAX_SOURCE_BYTES = 20_000
MAX_AST_NODES = 6_000
MAX_AST_DEPTH = 60


def import_allowed(module: str, names: tuple[str, ...] | list[str] = ()) -> bool:
    """``import a.b`` needs ``a.b`` listed exactly. ``from a import x`` needs ``a`` listed, or ``a.x`` for every x."""
    if module in ALLOWED_MODULES:
        return True
    return bool(names) and all(f"{module}.{n}" in ALLOWED_MODULES for n in names)


# Bare names user code may not use at all (they are also absent from the restricted builtins).
BANNED_NAMES = frozenset(
    {
        "exec", "eval", "compile", "open", "input", "breakpoint", "getattr", "setattr", "delattr", "hasattr",
        "globals", "locals", "vars", "dir", "help", "memoryview", "exit", "quit", "copyright", "credits",
        "license", "super", "bytearray", "__import__", "__builtins__", "__build_class__", "__loader__", "__spec__",
        "__file__", "__name__", "__doc__", "__package__",
    }
)  # fmt: skip

# Attribute names refused wherever they appear (a.b, from m import b). Modules reachable as
# attributes of allowed packages (``pd.io.common.os``), frame and code introspection, string-format
# attribute traversal, in-process evaluators and file or network IO.
BANNED_ATTRS = frozenset(
    {
        # modules and escape hatches
        "os", "sys", "io", "subprocess", "socket", "ctypes", "ctypeslib", "importlib", "builtins", "pathlib",
        "shutil", "pickle", "marshal", "signal", "threading", "multiprocessing", "inspect", "gc",
        "lib", "testing", "test", "f2py", "distutils", "core", "compat", "modules", "posix", "nt", "tempfile",
        "urllib", "http", "requests", "webbrowser", "runpy", "code", "codeop", "site", "sysconfig", "platform",
        "system", "popen", "spawn", "fork", "kill", "environ", "getenv", "putenv", "mro", "style", "Styler", "CodeType", "FunctionType", "LambdaType", "MethodType", "ModuleType",
        "FrameType", "TracebackType", "GeneratorType", "CoroutineType", "CellType", "new_class", "prepare_class",
        # evaluators and string-format traversal
        "eval", "query", "exec", "execfile", "format", "format_map", "compile_command",
        # file, network and display IO
        "open", "load", "loadtxt", "genfromtxt", "fromfile", "tofile", "memmap", "DataSource", "as_strided",
        "ExcelWriter", "ExcelFile", "HDFStore", "dump", "fromregex", "recfromcsv", "recfromtxt",
        "savefig", "imsave", "imread", "use", "switch_backend", "rc_file", "rc_params_from_file",
        "load_dataset", "get_dataset_names", "get_data_home", "to_image", "to_clipboard", "to_gbq",
        "to_latex", "to_pickle", "to_csv", "to_sql", "to_hdf", "to_excel", "to_parquet", "to_feather",
        "to_orc", "to_stata", "to_xml", "to_html_file", "write", "writelines", "read", "readline", "readlines",
        # frame, traceback and code introspection
        "gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code", "cr_await", "ag_frame", "ag_code",
        "f_globals", "f_locals", "f_builtins", "f_back", "f_code", "f_trace", "tb_frame", "tb_next",
        "func_globals", "func_code",
    }
)  # fmt: skip

# ``to_*`` names that return in-memory values; every other ``to_*`` is refused.
ALLOWED_TO = frozenset(
    {
        "to_dict", "to_list", "to_numpy", "to_frame", "to_string", "to_datetime", "to_numeric", "to_timedelta",
        "to_period", "to_timestamp", "to_records", "to_json", "to_markdown", "to_html", "to_series",
        "to_flat_index", "to_pydatetime", "to_pytimedelta", "to_julian_date", "to_native_types",
        "to_dense", "to_tuples", "to_pydatetime",
    }
)  # fmt: skip

_BANNED_PREFIXES = ("read_", "write_", "save", "load_", "gi_", "cr_", "ag_", "tb_", "co_", "im_", "rc_file")


def attr_banned(name: str) -> bool:
    """True when an attribute name may not be used in user code: private/dunder names, the BANNED_ATTRS list, `to_*` except ALLOWED_TO, and read_/write_/save/load_ and generator/frame internals prefixes."""
    if name.startswith("_") or name in BANNED_ATTRS:
        return True
    if name.startswith("to_"):
        return name not in ALLOWED_TO
    return name.startswith(_BANNED_PREFIXES)
