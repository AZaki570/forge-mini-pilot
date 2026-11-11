"""Demo mode: scripted answers through the real checks, so the screens can be shown without any API call."""
import pandas as pd
import pytest

import api.main as main
from api.main import MountedDataset, QueryRequest
from forge.prep import parse_dictionary
from verification import demo
from verification.benchmark_runner import DATA_PATH, DICTIONARY_PATH, load_benchmark

Q01 = next(row for row in load_benchmark() if row["id"] == "Q01")


def _no_model(*args, **kwargs):
    raise AssertionError("demo mode must never touch a model")


@pytest.fixture
def demo_on(monkeypatch, tmp_path):
    monkeypatch.setenv(demo.DEMO_ENV, "1")
    frame, dictionary = pd.read_csv(DATA_PATH), pd.read_csv(DICTIONARY_PATH)
    monkeypatch.setitem(main._datasets, "synthetic",
                        MountedDataset(frame=frame, dictionary=dictionary, columns=parse_dictionary(dictionary)))
    for name in ("classify_task", "create_sql_workflow", "checker_llm", "get_model_selection_status"):
        monkeypatch.setattr(main, name, _no_model)
    monkeypatch.setattr(main, "QUESTION_LOG", tmp_path / "log.jsonl")


def ask(question):
    return main.query(QueryRequest(dataset_id="synthetic", question=question)).result


def test_demo_is_off_unless_switched_on(monkeypatch):
    monkeypatch.delenv(demo.DEMO_ENV, raising=False)
    assert demo.is_demo() is False


def test_demo_answers_a_benchmark_question_without_any_model(demo_on):
    result = ask(Q01["question"])
    assert result.metadata.cross_check.status == "agreed"
    assert result.data.rows == [{"n": 40}]
    assert result.metadata.answer_id in main._checked_answers
    assert any("Demo mode" in note for note in result.metadata.assumptions)


def test_demo_question_matching_ignores_case_and_spaces(demo_on):
    assert ask("  " + Q01["question"].upper() + " ").metadata.cross_check.status == "agreed"


def test_demo_wrong_question_ends_in_cannot_verify(demo_on):
    result = ask(demo.DEMO_WRONG_QUESTION)
    assert result.metadata.cross_check.status == "disagreed"
    assert result.data is None


def test_demo_unknown_question_says_so(demo_on):
    result = ask("How many giraffes?")
    assert result.status == "error"
    assert "Demo mode" in result.error
