"""End to end through the real child process: happy paths, limits, isolation, error reporting."""
import base64
import subprocess
import sys
import threading
import time

import pandas as pd
import pytest

from py_sandbox import runner
from py_sandbox.runner import PythonBusy, _finish, check_plotly_json, _Failed
from sandbox_helpers import AGE_SUM, DICTIONARY, FRAME, run

PNG = b"\x89PNG\r\n\x1a\n"


def png_of(result):
    assert result["image"], result
    header, data = result["image"].split(",", 1)
    assert header == "data:image/png;base64"
    raw = base64.b64decode(data)
    assert raw.startswith(PNG)
    return raw


# ---------------------------------------------------------------------------------- happy paths
def test_groupby_result_table():
    r = run("import pandas as pd\nresult = patients.groupby('sex')['age'].mean().round(1)")
    assert r["status"] == "success", r
    assert r["columns"] == ["sex", "age"]
    assert {row["sex"]: row["age"] for row in r["rows"]} == {"F": 46.8, "M": 72.0}
    assert r["total_rows"] == 2 and not r["truncated"]


def test_print_is_captured_and_data_is_available():
    r = run("print(len(patients), list(patients.columns))\nprint(dictionary['column'].tolist())")
    assert r["status"] == "success"
    assert r["stdout"] == "8 ['patient_id', 'age', 'sex', 'died']\n['age', 'sex', 'died']\n"
    assert r["rows"] == [] and r["image"] is None


def test_scipy_stats_ttest():
    r = run(
        "from scipy import stats\n"
        "a = patients.loc[patients['sex'] == 'F', 'age']\nb = patients.loc[patients['sex'] == 'M', 'age']\n"
        "res = stats.ttest_ind(a, b)\nresult = {'p': float(res.pvalue)}"
    )
    assert r["status"] == "success", r
    assert 0 < r["rows"][0]["value"] < 1


def test_sql_helper_returns_a_dataframe():
    r = run("import pandas as pd\ndf = sql('SELECT sex, COUNT(*) AS n FROM patients GROUP BY sex ORDER BY sex')\nprint(isinstance(df, pd.DataFrame))\nresult = df")
    assert r["status"] == "success", r
    assert r["rows"] == [{"sex": "F", "n": 4}, {"sex": "M", "n": 4}]


def test_sql_helper_allows_set_operations_like_the_sql_tab():
    r = run("result = sql('SELECT age FROM patients WHERE age < 40 UNION SELECT age FROM patients WHERE age > 85')")
    assert r["status"] == "success", r
    assert sorted(row["age"] for row in r["rows"]) == [30, 90]


@pytest.mark.parametrize(
    "query",
    [
        "DROP TABLE patients",
        "DELETE FROM patients",
        "CREATE TABLE x AS SELECT 1",
        "COPY patients TO '/tmp/x.csv'",
        "SELECT * FROM read_csv('/etc/passwd')",
        "ATTACH '/tmp/x.db'",
        "SELECT 1; SELECT 2",
        "PRAGMA database_list",
        "INSTALL httpfs",
    ],
)
def test_sql_helper_uses_the_validated_read_only_path(query):
    r = run(f"sql({query!r})")
    assert r["status"] == "error" and r["stage"] == "execution"
    assert "ValueError" in r["error"]
    assert r["line"] == 1


def test_sql_helper_caps_rows_instead_of_truncating_silently():
    r = run("sql('SELECT a.age FROM patients a CROSS JOIN patients b CROSS JOIN patients c CROSS JOIN patients d')")
    assert r["status"] == "error" and "1000 rows" in r["error"]


def test_sql_helper_call_budget(monkeypatch):
    r = run("for i in range(5):\n    sql('SELECT 1 FROM patients LIMIT 1')", overrides={"max_sql_calls": 3})
    assert r["status"] == "error" and "at most 3" in r["error"]


def test_matplotlib_figure_is_returned_as_png():
    r = run("import matplotlib.pyplot as plt\nplt.hist(patients['age'])\nplt.title('Ages')", overrides={"wall_seconds": 60})
    assert r["status"] == "success", r
    png_of(r)


def test_seaborn_figure_is_returned_as_png():
    r = run("import seaborn as sns\nsns.set_theme()\nax = sns.barplot(data=patients, x='sex', y='age')", overrides={"wall_seconds": 60})
    assert r["status"] == "success", r
    png_of(r)


def test_plotly_figure_comes_back_as_data_for_the_browser_to_draw():
    r = run(
        "import plotly.express as px\nfig = px.bar(patients.groupby('sex', as_index=False)['age'].mean(), x='sex', y='age')",
        overrides={"wall_seconds": 90},
    )
    assert r["status"] == "success", r
    # no browser engine on the server: the checked figure is sent as plain data (traces and layout)
    assert r["image"] is None and r["image_error"] is None
    assert r["figure"]["data"] and r["figure"]["data"][0]["type"] == "bar"
    assert isinstance(r["figure"]["layout"], dict)


def test_plotly_figure_with_remote_image_is_not_fetched():
    r = run(
        "import plotly.graph_objects as go\nfig = go.Figure(go.Bar(x=[1], y=[2]))\n"
        "fig.add_layout_image(source='https://example.com/x.png')",
        overrides={"wall_seconds": 60},
    )
    assert r["status"] == "success"
    assert r["image"] is None and r["figure"] is None and "URL" in r["image_error"]


def test_plotly_json_checks():
    ok = '{"data":[{"type":"bar","x":[1],"y":[2]}],"layout":{"title":{"text":"Rate: 5% (n=3)"}}}'
    check_plotly_json(ok)
    for bad in [
        '{"data":[],"layout":{"images":[{"source":"https://example.com/x.png"}]}}',
        '{"data":[],"layout":{"images":[{"source":"//example.com/x.png"}]}}',
        '{"data":[],"layout":{"images":[{"source":"file:///etc/passwd"}]}}',
        '{"data":[{"type":"scattermapbox","lat":[1],"lon":[1]}]}',
        '{"data":[{"type":"choropleth","locations":["USA"]}]}',
        '{"data":[],"layout":{"geo":{"projection":{"type":"orthographic"}}}}',
        '{"data":[],"layout":{"mapbox":{"style":"open-street-map"}}}',
        '{"data":[{"type":"bar","x":["http://x"]}]}',
        "not json",
        "[1]",
    ]:
        with pytest.raises(_Failed):
            check_plotly_json(bad)
    check_plotly_json('{"data":[],"layout":{"images":[{"source":"data:image/png;base64,AAAA"}]}}')


def test_no_result_and_no_figure_is_fine():
    r = run("x = 1 + 1")
    assert r["status"] == "success" and r["rows"] == [] and r["image"] is None


@pytest.mark.parametrize(
    "expr, columns",
    [
        ("patients['age']", ["age"]),
        ("patients['age'].describe()", ["index", "age"]),
        ("42", ["result"]),
        ("'text'", ["result"]),
        ("[1, 2, 3]", ["value"]),
        ("{'a': 1, 'b': 2}", ["key", "value"]),
        ("[{'a': 1}, {'a': 2}]", ["a"]),
    ],
)
def test_result_shapes(expr, columns):
    r = run(f"result = {expr}")
    assert r["status"] == "success", r
    assert r["columns"] == columns


def test_unsupported_result_type_is_reported():
    r = run("result = lambda: 1")
    assert r["status"] == "error" and "result must be" in r["error"]


def test_values_use_the_sql_serializer():
    r = run(
        "import pandas as pd\nimport numpy as np\nimport datetime\n"
        "result = pd.DataFrame({'ts': [pd.Timestamp('2020-01-02 03:04:05'), pd.NaT], 'f': [1.5, float('nan')], "
        "'i': np.array([1, 2], dtype='int64'), 'd': [datetime.date(2020, 1, 2), None], 'td': pd.to_timedelta([1, 2], unit='D')})"
    )
    assert r["status"] == "success", r
    assert r["rows"][0] == {"ts": "2020-01-02T03:04:05", "f": 1.5, "i": 1, "d": "2020-01-02", "td": "1 days 00:00:00"}
    assert r["rows"][1] == {"ts": None, "f": None, "i": 2, "d": None, "td": "2 days 00:00:00"}


def test_child_serializer_matches_the_sql_tabs_serializer():
    import datetime
    import decimal

    import numpy as np

    from py_sandbox.child import json_value
    from sql_agent.tools.execution import _serialize_value

    samples = [
        None, True, 3, 2.5, float("nan"), float("inf"), "x", decimal.Decimal("1.5"), datetime.date(2020, 1, 2),
        datetime.datetime(2020, 1, 2, 3, 4), datetime.time(1, 2), pd.Timestamp("2020-01-01"),
        pd.Timedelta(days=1), np.int64(4), np.float64(1.25), np.float64("nan"), np.bool_(True),
        [1, np.int64(2)], {"a": np.float32(1.5)},
    ]  # fmt: skip
    for value in samples:
        assert json_value(value) == _serialize_value(value), value


def test_row_and_column_caps():
    r = run("import pandas as pd\nresult = pd.DataFrame({'a': range(5000)})")
    assert r["row_count"] == 1000 and r["total_rows"] == 5000 and r["truncated"]
    r = run("import pandas as pd\nresult = pd.DataFrame([[0] * 150])")
    assert len(r["columns"]) == 100 and r["columns_truncated"]


def test_duplicate_column_names_are_made_unique():
    r = run("import pandas as pd\nresult = pd.DataFrame([[1, 2]], columns=['a', 'a'])")
    assert r["columns"] == ["a", "a_2"]


# ---------------------------------------------------------------------------------- isolation
def test_mutating_patients_changes_neither_the_dataset_nor_later_runs():
    before = FRAME.copy()
    r = run("patients['age'] = 0\npatients.drop(patients.index, inplace=True)\nresult = sql('SELECT SUM(age) AS s FROM patients')")
    assert r["status"] == "success", r
    assert r["rows"][0]["s"] == AGE_SUM  # sql() reads the original data
    pd.testing.assert_frame_equal(FRAME, before)
    again = run("result = patients['age'].sum()")
    assert again["rows"][0]["result"] == AGE_SUM


def test_runs_do_not_share_state():
    run("leaked = 123\nimport pandas as pd\npd.options.display.max_rows = 3")
    r = run("try:\n    leaked\n    result = 'shared'\nexcept NameError:\n    result = 'clean'\nimport pandas as pd\nresult = [result, pd.options.display.max_rows]")
    assert r["rows"] == [{"value": "clean"}, {"value": 60}]


# ---------------------------------------------------------------------------------- limits
def leftover_children():
    out = subprocess.run(["pgrep", "-f", "sq-py-"], capture_output=True, text=True).stdout.split()
    return [pid for pid in out if pid]


def test_infinite_loop_is_killed_by_the_wall_clock():
    started = time.monotonic()
    r = run("while True:\n    pass", overrides={"wall_seconds": 2.5, "cpu_seconds": 60})
    assert r["status"] == "error" and r["stage"] == "limit" and "longer than" in r["error"]
    assert time.monotonic() - started < 10
    time.sleep(0.3)
    assert not leftover_children()


def test_cpu_limit_stops_a_busy_loop_even_with_a_long_wall_clock():
    r = run("while True:\n    pass", overrides={"wall_seconds": 30, "cpu_seconds": 1})
    assert r["status"] == "error" and r["stage"] == "limit" and "CPU" in r["error"]


def test_sleep_free_regex_blowup_is_bounded():
    r = run("import re\nre.match('(a+)+$', 'a' * 40 + 'b')", overrides={"wall_seconds": 3, "cpu_seconds": 60})
    assert r["status"] == "error" and r["stage"] == "limit"


def test_memory_bomb_is_stopped():
    r = run(
        "import numpy as np\nkeep = []\nwhile True:\n    keep.append(np.ones(5 * 10**6))",
        overrides={"memory_mb": 700, "wall_seconds": 30},
    )
    assert r["status"] == "error" and r["stage"] == "limit"
    assert "memory" in r["error"] or "resource" in r["error"] or "abort" in r["error"]


def test_huge_print_output_is_capped():
    r = run("for i in range(30):\n    print('x' * 1000)", overrides={"stdout_bytes": 5000})
    assert r["status"] == "success" and r["stdout_truncated"]
    assert len(r["stdout"].encode()) <= 5000


def test_runaway_print_loop_is_stopped_not_buffered():
    r = run("while True:\n    print('x' * 1000)", overrides={"stdout_bytes": 5000, "wall_seconds": 10})
    assert r["status"] == "error"
    assert "output limit" in r["error"]
    assert len(r["stdout"].encode()) <= 5000


def test_deep_recursion_is_an_ordinary_error():
    r = run("def f(n):\n    return f(n + 1)\nf(0)")
    assert r["status"] == "error" and "RecursionError" in r["error"] and r["line"] == 2


def test_big_allocation_in_one_expression_is_an_error_not_a_crash():
    r = run("x = 'a' * (10 ** 12)", overrides={"memory_mb": 600})
    assert r["status"] == "error"


def test_very_long_source_is_refused():
    r = run("x = 1\n" * 5000)
    assert r["status"] == "error" and r["stage"] == "validation" and "too long" in r["error"]


# ---------------------------------------------------------------------------------- concurrency
def test_busy_when_both_slots_are_taken():
    assert runner._SLOTS.acquire(blocking=False) and runner._SLOTS.acquire(blocking=False)
    try:
        with pytest.raises(PythonBusy):
            run("x = 1")
    finally:
        runner._SLOTS.release()
        runner._SLOTS.release()
    assert run("x = 1")["status"] == "success"


def test_real_concurrency_third_run_is_refused():
    results: list = []

    def slow():
        results.append(run("while True:\n    pass", overrides={"wall_seconds": 4, "cpu_seconds": 60}))

    threads = [threading.Thread(target=slow) for _ in range(2)]
    for t in threads:
        t.start()
    time.sleep(1.0)
    try:
        with pytest.raises(PythonBusy):
            run("x = 1")
    finally:
        for t in threads:
            t.join()
    assert len(results) == 2
    assert run("x = 1")["status"] == "success"


# ---------------------------------------------------------------------------------- error reporting
def test_errors_carry_type_message_and_user_line_only():
    r = run("x = 1\ny = [1, 2][5]\n")
    assert r["status"] == "error" and r["stage"] == "execution"
    assert r["error"] == "IndexError: list index out of range" and r["line"] == 2


def test_error_inside_a_helper_function_reports_the_user_line():
    r = run("def f(d):\n    return d['nope']\n\nresult = f({'a': 1})\n")
    assert r["line"] == 2 and r["error"].startswith("KeyError")


def test_library_errors_report_the_user_line_not_library_paths():
    r = run("import pandas as pd\nx = 1\nresult = patients['missing_column']")
    assert r["line"] == 3 and "KeyError" in r["error"]
    assert "site-packages" not in r["error"] and "Traceback" not in r["error"] and "File \"" not in r["error"]


def test_error_text_does_not_leak_server_paths_or_environment(tmp_path):
    secrets = [sys.prefix, str(tmp_path), "/Users/", "site-packages", "/private/var", "Traceback"]
    for code in [
        "import pandas as pd\nraise ValueError(pd.__file__ if False else 'plain')",
        "import numpy as np\nnp.linalg.inv(np.zeros((2, 2)))",
        "import pandas as pd\npd.DataFrame({'a': [1]}).merge(pd.DataFrame({'b': [1]}), on='zz')",
        "import json\njson.loads('{')",
    ]:
        r = run(code)
        assert r["status"] == "error"
        for s in secrets:
            assert s not in r["error"], (code, r["error"])


def test_finish_scrubs_nothing_but_formats_missing_fields():
    out = _finish({"ok": False, "error": "boom", "stage": "execution"}, ".", runner.DEFAULT_LIMITS)
    assert out["status"] == "error" and out["error"] == "boom" and out["rows"] == []


def test_validation_error_is_returned_not_raised():
    r = run("x = 1\nimport os")
    assert r["status"] == "error" and r["stage"] == "validation" and r["line"] == 2


def test_child_validates_again_when_given_unchecked_code():
    # Only the child's own validation is active here (the parent's result is ignored): static layer on.
    r = run("import os", _layers=frozenset({"static"}))
    assert r["status"] == "error" and r["stage"] == "validation"
