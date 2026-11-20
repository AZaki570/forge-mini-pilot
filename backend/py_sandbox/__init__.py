"""Controlled Python mode for the SQL Sandbox page.

Human-written code only; no model is ever involved. See ``runner.run_python`` for the entry point and
``policy`` for the module allow-list. Exports are loaded lazily so the child process, which imports
this package for ``policy``/``validator``/``child``, does not pull in the server's dependencies.
"""
from __future__ import annotations

__all__ = ["run_python", "PythonBusy", "sandbox_info", "python_sandbox_enabled"]


def __getattr__(name: str):
    if name in __all__:
        from . import runner

        return getattr(runner, name)
    raise AttributeError(name)
