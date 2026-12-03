"""Documentation questions: routing, the answer with its evidence, and the labelled result."""
import pytest

from question.general_answer import classify_with_model, docs_result, route_question
from rag import service


@pytest.mark.parametrize("question", [
    "How is cumulative intubation duration calculated?",
    "How was the discharge location column derived in the notebooks?",
    "Who are the authors of the research paper?",
    "What exclusion criteria does the study use for the cohort?",
])
def test_documentation_questions_are_routed_to_docs(question):
    assert route_question(question) == "docs"


@pytest.mark.parametrize("question", [
    "How many patients were ventilated for more than two days?",
    "What is the average age by sex?",
    "How was that calculated?",
    "Explain that query",
    "Which columns are related to HIV?",
])
def test_other_questions_are_not_documentation(question):
    assert route_question(question, True) != "docs"


def test_the_classifier_can_answer_docs_only_when_the_index_is_installed():
    assert classify_with_model("q", lambda system, user: "DOCS", docs=True) == "docs"
    assert classify_with_model("q", lambda system, user: "DOCS", docs=False) == "data"


class _Fake:
    def __init__(self, hits):
        self.hits = hits


def _hits():
    return [
        {"text": "Source document: n.ipynb\nSection: Ventilation\n\ncumsum of daily flag", "metadata": {"source_type": "notebook", "source_name": "n.ipynb", "section": "Ventilation", "assigned_columns": "cum_vent_days"}},
        {"text": "Section: Methods\n\nAdults were included.", "metadata": {"source_type": "research_paper", "source_name": "paper.md", "section": "Methods", "assigned_columns": "none detected"}},
    ]


def test_answer_returns_the_text_and_marks_the_cited_excerpts(monkeypatch):
    monkeypatch.setattr(service, "_resources", lambda: (object(), object()))
    monkeypatch.setattr("rag.rag_core.retrieve_sections", lambda **kw: _hits())
    text, evidence = service.answer("How is cumulative ventilation calculated?", lambda system, user: "It is a running sum [1].")
    assert text == "It is a running sum [1]."
    assert [e["cited"] for e in evidence] == [True, False]
    assert evidence[0]["columns"] == "cum_vent_days" and evidence[1]["columns"] is None
    assert "Source document" not in evidence[0]["excerpt"]


def test_no_excerpts_means_no_documentation_answer(monkeypatch):
    monkeypatch.setattr(service, "_resources", lambda: (object(), object()))
    monkeypatch.setattr("rag.rag_core.retrieve_sections", lambda **kw: [])
    assert service.answer("anything", lambda system, user: "x") is None


def test_the_result_is_labelled_and_has_no_table():
    result = docs_result("q", "Answer [1].", [{"rank": 1, "source_type": "notebook", "source_name": "n", "section": "s", "excerpt": "e", "cited": True}])
    assert result.metadata.cross_check.category == "docs_answer"
    assert result.data is None and result.evidence[0].cited is True


def test_it_is_off_without_the_packages_or_when_switched_off(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_RAG", "off")
    assert service.available() is False


def test_warm_up_loads_the_resources_once(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "available", lambda: True)
    monkeypatch.setattr(service, "_resources", lambda: calls.append(1) or (object(), object()))
    assert service.warm_up() is True and calls == [1]


def test_warm_up_does_nothing_without_the_index(monkeypatch):
    monkeypatch.setattr(service, "available", lambda: False)
    assert service.warm_up() is False


def test_a_failed_warm_up_does_not_raise(monkeypatch):
    monkeypatch.setattr(service, "available", lambda: True)

    def boom():
        raise RuntimeError("no model")

    monkeypatch.setattr(service, "_resources", boom)
    assert service.warm_up() is False
