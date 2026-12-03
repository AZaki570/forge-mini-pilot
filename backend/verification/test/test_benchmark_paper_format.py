"""benchmark_paper.csv holds published CarpeDiem numbers. It runs on the real data inside Azure only."""
from pathlib import Path

import pandas as pd

PATH = Path(__file__).resolve().parents[2] / "forge" / "benchmark_paper.csv"
COLUMNS = ["id", "question", "published_value", "unit", "tolerance", "dataset_version", "source", "note"]
UNITS = {"patients", "icu_stays", "patient_days", "percent", "value", "text", "episodes"}


def test_paper_benchmark_is_well_formed():
    paper = pd.read_csv(PATH, dtype=str, keep_default_na=False)
    assert list(paper.columns) == COLUMNS
    assert paper["id"].is_unique
    assert set(paper["unit"]) <= UNITS
    assert all(float(value) >= 0 for value in paper["published_value"])
    assert all(float(tol) >= 0 for tol in paper["tolerance"])
    assert all(paper["question"].str.strip()) and all(paper["source"].str.strip())
    assert paper["dataset_version"].nunique() == 1  # one version per file; numbers differ between versions


def test_counts_must_match_exactly():
    paper = pd.read_csv(PATH, dtype=str, keep_default_na=False)
    counts = paper[paper["unit"].isin(["patients", "icu_stays", "patient_days", "episodes"])]
    assert len(counts) > 0
    assert all(float(tol) == 0 for tol in counts["tolerance"])
