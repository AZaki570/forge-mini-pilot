import os
import subprocess
import sys
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
Q01 = pd.read_csv(REPO_ROOT / "benchmark.csv").set_index("id").loc["Q01"].question


def run(script, *args, cwd, stdin="", env=None):
    return subprocess.run([sys.executable, str(REPO_ROOT / script), *args], cwd=cwd,
                          input=stdin, capture_output=True, text=True, timeout=300,
                          env={**os.environ, **(env or {})})


def dirty_data(tmp_path):
    df = pd.read_csv(REPO_ROOT / "data" / "icu_synthetic_patient_days.csv")
    df.loc[0, "age_years"] = 999
    path = tmp_path / "dirty.csv"
    df.to_csv(path, index=False)
    return {"DATA_PATH": str(path)}


def test_pilot_fake_answers_q01(tmp_path):
    result = run("pilot.py", Q01, "--fake", "--yes", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "ANSWER: 40" in result.stdout


def test_pilot_fake_unknown_question_exits_cleanly(tmp_path):
    result = run("pilot.py", "How many giraffes?", "--fake", "--yes", cwd=tmp_path)
    assert "Traceback" not in result.stderr
    assert "benchmark" in result.stdout
    assert "ANSWER" not in result.stdout


def test_pilot_asks_before_fixing_and_respects_no(tmp_path):
    result = run("pilot.py", Q01, "--fake", cwd=tmp_path, stdin="n\n", env=dirty_data(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "values like 999" in result.stdout
    assert "Fixed" not in result.stdout


def test_pilot_applies_confirmed_fix(tmp_path):
    result = run("pilot.py", Q01, "--fake", cwd=tmp_path, stdin="y\n", env=dirty_data(tmp_path))
    assert "Fixed age_years:sentinel: changed 1 rows" in result.stdout
    assert "ANSWER: 40" in result.stdout


def test_score_fake_is_perfect(tmp_path):
    result = run("score.py", "--fake", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "Score: 12/12 correct, 0 wrong, 0 can't verify" in result.stdout
    assert result.stdout.count("PASS  Q") == 12
    results = pd.read_csv(tmp_path / "results.csv")
    assert len(results) == 12
