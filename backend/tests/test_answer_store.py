"""Verified-answer store: an exact repeat of an agreed question is served from disk with no model call. No real model."""
import types

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import api.main as main
from core import answer_store
from sql_agent.result_builder import build_error_final_result, build_success_final_result
from sql_agent.state import CrossCheck, QueryMetadata

Q = "How many patients were ventilated?"


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("SECUREQUERY_ANSWER_STORE_PATH", str(tmp_path / "a.sqlite"))
    for name in ("SECUREQUERY_ANSWER_STORE", "SECUREQUERY_ANSWER_STORE_MAX_DAYS", "SECUREQUERY_ANSWER_STORE_MAX_ENTRIES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SECUREQUERY_ANSWER_STORE_AUTO", "on")  # most tests below are about reuse, not about when to save
    answer_store._ready.clear()
    main._checked_answers.clear()
    main._awaiting.clear()


def agreed(question=Q, status="agreed"):
    out = build_success_final_result(
        question=question, sql="SELECT 1", tables_used=["t"],
        execution={"status": "success", "columns": ["n"], "rows": [{"n": 3}], "row_count": 1, "truncated": False},
        generation={"answer_title": "Answer", "counted_by": "value"})
    out.metadata = out.metadata or QueryMetadata()
    out.metadata.cross_check = CrossCheck(status=status)
    out.metadata.answer_id = "aid1"
    return out


class Harness:
    def __init__(self, monkeypatch, result=None, fp="fp1"):
        self.calls = 0
        self.result = result or agreed()
        self.mounted = types.SimpleNamespace(fingerprint=fp, frame=pd.DataFrame({"a": [1]}))
        monkeypatch.setattr(main, "_find_dataset", lambda request: self.mounted)
        monkeypatch.setattr(main, "_scoped", lambda mounted, scope: mounted)
        monkeypatch.setattr(main, "_run_sql_agent", self.run)
        monkeypatch.setattr(main, "_run_visualization_agent", lambda result, mounted, scoped=False: result)
        self.client = TestClient(main.app)

    def run(self, request, mounted, on_status=None, **kwargs):
        self.calls += 1
        return self.result.model_copy(deep=True)

    def ask(self, question=Q, **extra):
        response = self.client.post("/v1/query", json={"dataset_id": "d", "question": question, **extra})
        assert response.status_code == 200, response.text
        return response.json()["result"]


def test_repeat_is_served_without_a_model_call_and_marked_reused(monkeypatch):
    h = Harness(monkeypatch)
    first = h.ask()
    assert h.calls == 1 and first["metadata"].get("reused") is None
    again = h.ask("  how many patients were VENTILATED ?? ")
    assert h.calls == 1
    reused = again["metadata"]["reused"]
    assert reused["at"] and "calls_saved" in reused and "tokens_saved" in reused
    assert again["answer"] == first["answer"] and again["metadata"]["answer_id"] == "aid1"


def test_fresh_recomputes_and_replaces(monkeypatch):
    h = Harness(monkeypatch)
    h.ask()
    h.ask(fresh=True)
    assert h.calls == 2
    h.ask()
    assert h.calls == 2


def test_only_agreed_successes_are_stored(monkeypatch):
    h = Harness(monkeypatch, result=agreed(status="not_checked"))
    h.ask(); h.ask()
    assert h.calls == 2
    h.result = build_error_final_result(question=Q, error="x")
    h.ask(); h.ask()
    assert h.calls == 4


def test_history_and_scope_are_never_stored_or_reused(monkeypatch):
    h = Harness(monkeypatch)
    history = [{"role": "user", "content": "hi"}]
    h.ask(conversation_history=history); h.ask(conversation_history=history)
    assert h.calls == 2
    h.ask(scope={"column": "pid", "id": "P1"}); h.ask(scope={"column": "pid", "id": "P1"})
    assert h.calls == 4
    h.ask()  # plain question still not stored by the earlier ones
    assert h.calls == 5
    h.ask()
    assert h.calls == 5


def test_other_data_or_pipeline_or_off_does_not_match(monkeypatch):
    h = Harness(monkeypatch)
    h.ask()
    h.mounted.fingerprint = "fp2"
    h.ask()
    assert h.calls == 2
    monkeypatch.setattr(answer_store, "PIPELINE_VERSION", "3")
    h.ask()
    assert h.calls == 3
    monkeypatch.setenv("SECUREQUERY_ANSWER_STORE", "off")
    h.ask(); h.ask()
    assert h.calls == 5


def test_new_fingerprint_drops_the_old_entries_of_that_dataset():
    r = agreed().model_dump(mode="json")
    answer_store.store("d", "old", Q, "p", r, answer_id="x")
    answer_store.store("d", "new", Q, "p", r, answer_id="y")
    assert answer_store.lookup("old", Q, "p") is None and answer_store.lookup("new", Q, "p")


def test_expiry_and_lru_cap(monkeypatch):
    r = agreed().model_dump(mode="json")
    answer_store.store("d", "f", Q, "p", r, answer_id="x")
    now = answer_store.time.time()
    monkeypatch.setattr(answer_store.time, "time", lambda: now + 31 * 86_400)
    assert answer_store.lookup("f", Q, "p") is None
    monkeypatch.setenv("SECUREQUERY_ANSWER_STORE_MAX_DAYS", "0")
    assert answer_store.lookup("f", Q, "p") is not None
    monkeypatch.setenv("SECUREQUERY_ANSWER_STORE_MAX_ENTRIES", "2")
    ticks = iter(range(1, 100))
    monkeypatch.setattr(answer_store.time, "time", lambda: now + next(ticks))
    for i in range(4):
        answer_store.store("d", "f", f"q{i}", "p", r, answer_id=str(i))
    kept = [i for i in range(4) if answer_store.lookup("f", f"q{i}", "p")]
    assert 3 in kept and 0 not in kept and len(kept) <= 2  # the entry just used by the earlier hit also counts


def test_thumbs_down_removes_the_entry(monkeypatch):
    h = Harness(monkeypatch)
    h.ask()
    h.client.post("/v1/feedback", json={"answer_id": "aid1", "rating": "down"})
    h.ask()
    assert h.calls == 2


def test_a_hit_keeps_the_answer_ratable_and_the_stream_reuses_too(monkeypatch):
    h = Harness(monkeypatch)
    h.ask()
    main._checked_answers.clear()  # as after a server restart
    h.ask()
    assert "aid1" in main._checked_answers
    with h.client.stream("POST", "/v1/query/stream", json={"dataset_id": "d", "question": Q}) as response:
        body = "".join(response.iter_text())
    assert "Reusing a verified answer" in body and '"reused"' in body and h.calls == 1


def test_a_broken_store_never_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("SECUREQUERY_ANSWER_STORE_PATH", str(tmp_path / "no" / "dir" / "a.sqlite"))
    h = Harness(monkeypatch)
    h.ask(); h.ask()
    assert h.calls == 2


def test_an_answer_is_saved_only_when_the_clinician_confirms_it(monkeypatch, tmp_path):
    monkeypatch.setenv("SECUREQUERY_ANSWER_STORE_AUTO", "off")
    monkeypatch.setattr(main.examples, "EXAMPLES_PATH", tmp_path / "examples.jsonl")
    h = Harness(monkeypatch)
    h.ask()
    answer_id = h.ask()["metadata"]["answer_id"]
    assert h.calls == 2  # nothing is confirmed yet, so nothing is reused
    main._remember_checked_answer(Q, "SELECT 1", ["a"], answer_id)  # the real pipeline does this when it checks the answer
    assert h.client.post("/v1/feedback", json={"answer_id": answer_id, "rating": "up"}).status_code == 200
    again = h.ask()
    assert h.calls == 2 and again["metadata"]["reused"]  # served from the store, with no model call


def test_a_thumbs_down_drops_the_waiting_answer(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_ANSWER_STORE_AUTO", "off")
    h = Harness(monkeypatch)
    answer_id = h.ask()["metadata"]["answer_id"]
    assert answer_id in main._awaiting
    h.client.post("/v1/feedback", json={"answer_id": answer_id, "rating": "down"})
    assert answer_id not in main._awaiting
