"""Verified-example library: questions and SQL a clinician marked helpful after both checks agreed.

The SQL agent gets the most related examples in its context. The checker never does.
Stored on the backend's own disk and git-ignored.
"""
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from .text import _tokens

EXAMPLES_PATH = Path(__file__).resolve().parents[1] / "verified_examples.jsonl"
_lock = threading.Lock()


def _load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def save(path: Path, question: str, sql: str) -> None:
    if any(item["question"] == question and item["sql"] == sql for item in _load(path)):
        return
    line = {"time": datetime.now(timezone.utc).isoformat(), "question": question, "sql": sql}
    with _lock, path.open("a") as file:
        file.write(json.dumps(line) + "\n")


def relevant(path: Path, question: str, k: int = 3) -> list[dict]:
    """Up to k saved examples sharing the most words with the question; none that share no words."""
    words = _tokens(question)
    scored = [(len(words & _tokens(item["question"])), index, item) for index, item in enumerate(_load(path))]
    scored = [entry for entry in scored if entry[0] > 0]
    scored.sort(key=lambda entry: (-entry[0], -entry[1]))  # most overlap first, then newest
    return [{"question": item["question"], "sql": item["sql"]} for _, _, item in scored[:k]]
