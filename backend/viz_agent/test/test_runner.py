"""The chart runner: renders PNGs, rejects unsafe SQL/forged specs/truncated results, uses a child process with an allow-listed environment, kills runaway scripts, and reports busy when all slots are taken."""

import os
import sys
import time

import pandas as pd
import pytest

from viz_agent import runner
from viz_agent.runner import RenderError, render_chart_png

PNG = b"\x89PNG\r\n\x1a\n"
FRAME = pd.DataFrame({"sex": ["F", "M"] * 6, "age": list(range(40, 52)), "unit": ["A", "A", "B"] * 4})
SQL = "SELECT sex, COUNT(*) AS n FROM patients GROUP BY sex ORDER BY sex"
SPEC = {"type": "bar", "x_axis": "sex", "y_axis": "n", "title": "By sex"}


def render(sql=SQL, spec=SPEC, library="seaborn", frame=FRAME):
    return render_chart_png(frame=frame, dictionary=pd.DataFrame(), sql=sql, presentation=spec, library=library)


def need(*modules):
    for m in modules:
        pytest.importorskip(m)


def test_seaborn_renders_a_png():
    need("seaborn", "matplotlib", "duckdb")
    assert render().startswith(PNG)


def test_plotly_renders_a_png_or_says_chrome_is_missing():
    need("plotly", "kaleido")
    try:
        png = render(library="plotly")
    except RenderError as exc:
        assert exc.status == 502 and "Chrome" in str(exc)
        pytest.skip("Chrome is not installed for kaleido")
    assert png.startswith(PNG)


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE patients",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT 1; SELECT 2",
        "SELECT nope FROM patients",
    ],
)
def test_unsafe_or_broken_sql_is_rejected(sql):
    with pytest.raises(RenderError) as exc:
        render(sql=sql)
    assert exc.value.status == 422


def test_forged_spec_is_rejected():
    for spec in (
        {"type": "bar", "x_axis": "nope", "y_axis": "n"},
        {"type": "bar", "x_axis": "sex", "y_axis": "sex"},
        {"type": "kaplan_meier", "x_axis": "sex", "y_axis": "n"},
        {"type": "table"},
    ):
        with pytest.raises(RenderError) as exc:
            render(spec=spec)
        assert exc.value.status == 422


def test_truncated_results_are_refused():
    big = pd.DataFrame({"k": range(1500), "v": range(1500)})
    with pytest.raises(RenderError) as exc:
        render(sql="SELECT k, v FROM patients", spec={"type": "scatter", "x_axis": "k", "y_axis": "v"}, frame=big)
    assert "capped" in str(exc.value)


def test_run_variant_never_shows_a_window_and_never_reads_files():
    from sql_agent.state import ColumnDefinition, Presentation, QueryData
    from viz_agent.codegen import build_scripts

    data = QueryData(
        columns=[ColumnDefinition(key="sex", label="sex", data_type="string"), ColumnDefinition(key="n", label="n", data_type="number")],
        rows=[{"sex": "F", "n": 1}, {"sex": "M", "n": 2}],
        row_count=2,
    )
    scripts = build_scripts(
        Presentation(type="bar", x_axis="sex", y_axis="n"), data, sql="SELECT 1", cohort_file="c.csv", run_output="/tmp/x.png"
    )
    for lib, code in scripts.items():
        assert "fig.show(" not in code and "plt.show(" not in code
        assert "read_csv" not in code and "import duckdb" not in code and "COHORT_PATH" not in code
        assert "/tmp/x.png" in code
    assert "matplotlib.use(\"Agg\")" in scripts["seaborn"]


def test_child_environment_is_an_allowlist(monkeypatch, tmp_path):
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "super-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "super-secret-2")
    out = tmp_path / "chart.png"
    script = f"import os\nopen({str(out)!r}, 'w').write(repr(dict(os.environ)))\n"
    dump = runner._execute(script, str(tmp_path), str(out)).decode()
    assert "super-secret" not in dump and "AZURE_OPENAI" not in dump and "ANTHROPIC" not in dump
    assert "MPLBACKEND" in dump


def test_runaway_script_is_killed_with_its_children(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "RUN_TIMEOUT_SECONDS", 1.0)
    pidfile = tmp_path / "child.pid"
    script = (
        "import subprocess, time\n"
        f"p = subprocess.Popen(['sleep', '60'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
        "time.sleep(60)\n"
    )
    with pytest.raises(RenderError) as exc:
        runner._execute(script, str(tmp_path), str(tmp_path / "never.png"))
    assert exc.value.status == 504
    pid = int(pidfile.read_text())
    time.sleep(0.5)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_busy_when_all_slots_taken():
    need("seaborn", "matplotlib", "duckdb")
    held = [runner._slots.acquire(blocking=False) for _ in range(2)]
    try:
        with pytest.raises(RenderError) as exc:
            render()
        assert exc.value.status == 429
    finally:
        for ok in held:
            if ok:
                runner._slots.release()
