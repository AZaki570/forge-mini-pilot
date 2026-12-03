"""Verified-example library: questions and SQL a clinician marked helpful after both checks agreed.

The SQL agent gets the most related examples in its context, as reference, never as instructions.
The checker never does. Examples are tied to the dataset's columns, so SQL saved for one dataset is
never offered for another. Stored on the backend's own disk and git-ignored.
"""
import hashlib
import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from core.state_dir import state_path

from .text import _tokens

EXAMPLES_PATH = state_path("verified_examples.jsonl")
MAX_QUESTION_CHARS = 300
MAX_SQL_CHARS = 2_000
_lock = threading.Lock()
_log = logging.getLogger("forge.sql_agent")


def schema_key(columns: Iterable[str]) -> str:
    """Identifies a dataset by its column names, so examples only reach data they were written for."""
    return hashlib.sha256(",".join(sorted(map(str, columns))).encode()).hexdigest()[:16]


def _load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    items = []
    for line in path.read_text().splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            _log.warning("EXAMPLES | skipped an unreadable line")
            continue
        if isinstance(item, dict) and {"question", "sql", "schema"} <= item.keys():
            items.append(item)
    return items


def save(path: Path, question: str, sql: str, schema: str) -> bool:
    """Saves a checked example. Returns False when the SQL is too long or fails the safety check."""
    from .validator import validate_sql  # imported here: the validator package imports this package's tools

    question = " ".join(question.split())[:MAX_QUESTION_CHARS]
    sql = sql.strip()
    if len(sql) > MAX_SQL_CHARS or not validate_sql(sql).get("valid"):
        return False
    with _lock:
        if any(item["question"] == question and item["sql"] == sql and item["schema"] == schema
               for item in _load(path)):
            return True
        line = {"time": datetime.now(timezone.utc).isoformat(), "schema": schema, "question": question, "sql": sql}
        with path.open("a") as file:
            file.write(json.dumps(line) + "\n")
    return True


def relevant(path: Path, question: str, schema: str, k: int = 3) -> list[dict]:
    """Up to k examples for the same columns sharing the most words with the question. Never raises."""
    try:
        words = _tokens(question)
        items = [item for item in _load(path) if item["schema"] == schema]
        scored = [(len(words & _tokens(item["question"])), index, item) for index, item in enumerate(items)]
        scored = [entry for entry in scored if entry[0] > 0]
        scored.sort(key=lambda entry: (-entry[0], -entry[1]))  # most overlap first, then newest
        return [{"question": item["question"], "sql": item["sql"]} for _, _, item in scored[:k]]
    except Exception:
        _log.warning("EXAMPLES | lookup failed; continuing without examples")
        return []
