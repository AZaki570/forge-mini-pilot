"""Tests for the Python sandbox routes (info and run): feature flag, dataset lookup, busy state and output handling.
"""
import pandas as pd
import pytest
from fastapi import HTTPException

from api import main
from api.main import MountedDataset, PythonRunRequest, python_info, python_run
from py_sandbox import runner
from py_sandbox.policy import ALLOWED_MODULES


@pytest.fixture(autouse=True)
def mounted_dataset():
    frame = pd.DataFrame({"age": [40, 55, 70, 82], "sex": ["F", "M", "F", "M"]})
    main._datasets["pysbx"] = MountedDataset(frame, pd.DataFrame(), {})
    yield
    main._datasets.pop("pysbx", None)


def run(code, dataset_id="pysbx"):
    return python_run(PythonRunRequest(dataset_id=dataset_id, code=code))


def test_info_lists_the_single_allow_list(monkeypatch):
    monkeypatch.delenv(runner.FLAG_ENV, raising=False)
    info = python_info()
    assert info.enabled is True
    assert info.allowed_modules == list(ALLOWED_MODULES)
    assert {"patients", "dictionary", "sql", "result", "fig"} <= set(info.provided_names)
    assert info.limits.max_rows == 1000


@pytest.mark.parametrize("value", ["0", "false", "off", "no"])
def test_flag_off_disables_run_with_404_and_reports_it(monkeypatch, value):
    monkeypatch.setenv(runner.FLAG_ENV, value)
    assert python_info().enabled is False
    with pytest.raises(HTTPException) as exc:
        run("x = 1")
    assert exc.value.status_code == 404 and "disabled" in exc.value.detail


def test_unknown_dataset_is_404():
    with pytest.raises(HTTPException) as exc:
        run("x = 1", dataset_id="nope")
    assert exc.value.status_code == 404


def test_bad_dataset_id_is_422():
    with pytest.raises(HTTPException) as exc:
        run("x = 1", dataset_id="../etc")
    assert exc.value.status_code == 422


def test_busy_is_429():
    assert runner._SLOTS.acquire(blocking=False) and runner._SLOTS.acquire(blocking=False)
    try:
        with pytest.raises(HTTPException) as exc:
            run("x = 1")
        assert exc.value.status_code == 429
    finally:
        runner._SLOTS.release()
        runner._SLOTS.release()


def test_happy_path_returns_table_and_stdout():
    r = run("print('hi')\nresult = patients.groupby('sex')['age'].max()")
    assert r.status == "success", r.error
    assert r.stdout == "hi\n"
    assert r.columns == ["sex", "age"]
    assert r.rows == [{"sex": "F", "age": 70}, {"sex": "M", "age": 82}]
    assert r.total_rows == 2 and r.image is None


def test_validation_error_shape():
    r = run("x = 1\nimport os")
    assert (r.status, r.stage, r.line) == ("error", "validation", 2)
    assert "os" in r.error and r.rows == []


def test_runtime_error_shape():
    r = run("a = 1\nb = a / 0")
    assert (r.status, r.stage, r.line) == ("error", "execution", 2)
    assert r.error.startswith("ZeroDivisionError")
