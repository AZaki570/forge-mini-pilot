"""Answers questions about how the dataset was built (its preparation notebooks) and what its research paper says,
from the prebuilt index in `chroma_db`. Documentation only: the index holds notebook sections and paper text, never
patient rows.

The packages (chromadb, sentence-transformers) and the embedding model load on the first question, not at start-up, so
the app runs without them; `available()` is then False and such questions go through the normal routes.
"""
from __future__ import annotations

import importlib.util
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("rag")

ModelCall = Callable[[str, str], str]

INDEX_DIR = Path(os.getenv("CHROMA_DB_PATH", Path(__file__).resolve().parent / "chroma_db"))
TOP_K = 5
MAX_EVIDENCE_CHUNKS = 6
EXCERPT_CHARS = 1_400
# A question this long may hold several things to look up: the planner splits it into separate searches.
PLAN_FROM_WORDS = 20

_lock = threading.Lock()
_loaded: dict[str, Any] = {}


def _off() -> bool:
    return os.getenv("SECUREQUERY_RAG", "on").strip().lower() in {"off", "0", "false", "no"}


def available() -> bool:
    """The index exists, the packages are installed, and it has not failed to load."""
    if _off() or _loaded.get("failed"):
        return False
    if not (INDEX_DIR / "chroma.sqlite3").exists():
        return False
    return all(importlib.util.find_spec(name) is not None for name in ("chromadb", "sentence_transformers"))


def _resources() -> tuple[Any, Any]:
    """The Chroma collection and the embedding model, loaded once."""
    with _lock:
        if "collection" not in _loaded:
            from .rag_core import DEFAULT_COLLECTION_NAME, DEFAULT_MODEL_NAME, load_embedding_model, open_chroma_collection

            try:
                _, collection = open_chroma_collection(INDEX_DIR, os.getenv("CHROMA_COLLECTION_NAME", DEFAULT_COLLECTION_NAME))
                model = load_embedding_model(os.getenv("JINA_MODEL_NAME", DEFAULT_MODEL_NAME))
            except Exception:
                _loaded["failed"] = True
                raise
            _loaded.update(collection=collection, model=model)
        return _loaded["collection"], _loaded["model"]


def warm_up() -> bool:
    """Load the index and the embedding model now (meant for a background thread at start-up), so the first
    documentation question does not wait for them. False when the index is not available or loading failed."""
    if not available():
        return False
    started = time.monotonic()
    try:
        _resources()
    except Exception:
        logger.exception("RAG WARM-UP FAILED | documentation questions will go the ordinary way")
        return False
    logger.info("RAG WARM-UP | index and model loaded in %.1fs", time.monotonic() - started)
    return True


def _evidence_needs(question: str, call: ModelCall | None) -> list[str]:
    """One search per distinct fact a long question asks for; the question itself for a short one or when planning fails."""
    if call is None or len(question.split()) < PLAN_FROM_WORDS:
        return [question]
    from .query_planner import QUERY_PLANNER_SYSTEM_PROMPT, build_query_planner_prompt, parse_evidence_needs

    try:
        return parse_evidence_needs(call(QUERY_PLANNER_SYSTEM_PROMPT, build_query_planner_prompt(question)), question)
    except Exception:
        logger.exception("RAG PLANNER FAILED | searching the question as asked")
        return [question]


def _evidence(hits: list[dict[str, Any]], answer: str) -> list[dict[str, Any]]:
    """The excerpts the model was given, in the order it was given them, marking those its answer cites."""
    from .rag_core import _trim_repeated_metadata

    cited = {int(n) for n in re.findall(r"\[(\d+)\]", answer)}
    out = []
    for rank, hit in enumerate(hits, start=1):
        metadata = hit["metadata"]
        section = str(metadata.get("section", ""))
        columns = str(metadata.get("assigned_columns", "") or "")
        out.append({
            "rank": rank,
            "source_type": str(metadata.get("source_type", "")),
            "source_name": str(metadata.get("source_name") or metadata.get("source_notebook") or "unknown source"),
            "section": section,
            "columns": None if columns in {"", "none detected"} else columns,
            "excerpt": _trim_repeated_metadata(hit["text"], section)[:EXCERPT_CHARS],
            "cited": rank in cited,
        })
    return out


def answer(question: str, call: ModelCall) -> tuple[str, list[dict[str, Any]]] | None:
    """The documentation answer and the evidence it rests on, or None when nothing was found or the model said nothing
    (the caller then treats the question as an ordinary one)."""
    from .rag_core import FAQ_SYSTEM_PROMPT, build_answer_prompt, retrieve_sections

    collection, model = _resources()
    needs = _evidence_needs(question, call)
    hits = retrieve_sections(collection=collection, model=model, question=question, top_k=TOP_K,
                             evidence_queries=needs, max_evidence_chunks=MAX_EVIDENCE_CHUNKS)
    if not hits:
        return None
    text = (call(FAQ_SYSTEM_PROMPT, build_answer_prompt(question, hits, needs)) or "").strip()
    return (text, _evidence(hits, text)) if text else None
