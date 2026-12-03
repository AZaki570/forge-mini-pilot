"""Verified answers kept on disk so a repeated question costs no model calls.

Only an answer both methods agreed on is stored, and it is reused only for an exact repeat of the same question on the same
data (same dataset fingerprint), by the same pipeline version and model provider. Nothing here ever raises into the
pipeline: a store that cannot be opened or written is logged once and the question is answered as if there were no store.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

logger = logging.getLogger("securequery")

# Bump this whenever a change can alter an answer (new rewrite, guard, form rule, prompt): old stored answers then
# stop matching. Clearing the store (delete the sqlite file) has the same effect.
from .state_dir import state_path

PIPELINE_VERSION = "2"  # 2: four charts per table answer, strict scope, dictionary-first rules

# Settings that change what the pipeline answers; they are part of the key.
_ANSWER_SETTINGS = (
    "SECUREQUERY_SPEC", "SECUREQUERY_CHECKER_SPEC", "SECUREQUERY_SPEC_DAY", "SECUREQUERY_CHECKER",
    "SECUREQUERY_CHECKER_REVIEW",
)
_DEFAULT_PATH = state_path("answer_store.sqlite")
_lock = threading.Lock()
_ready: set[str] = set()


def enabled() -> bool:
    return os.getenv("SECUREQUERY_ANSWER_STORE", "on").strip().lower() not in {"off", "0", "false", "no"}


def auto_save() -> bool:
    """Off by default: an answer is stored when a clinician confirms it (thumbs-up), not as soon as both checks agree.
    SECUREQUERY_ANSWER_STORE_AUTO=on stores every agreed answer."""
    return os.getenv("SECUREQUERY_ANSWER_STORE_AUTO", "off").strip().lower() in {"on", "1", "true", "yes"}


def _path() -> str:
    return os.getenv("SECUREQUERY_ANSWER_STORE_PATH", "").strip() or str(_DEFAULT_PATH)


def _int_setting(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, "").strip() or default))
    except ValueError:
        return default


def normalize(question: str) -> str:
    """Lower case, one space between words, no trailing punctuation: an exact-repeat key, nothing fuzzier."""
    text = " ".join((question or "").lower().split())
    return re.sub(r"[\s?.!]+$", "", text)


def pipeline_key(provider: str) -> str:
    settings = "|".join(f"{name}={os.getenv(name, '')}" for name in _ANSWER_SETTINGS)
    return f"{PIPELINE_VERSION}:{provider}:{hashlib.sha256(settings.encode()).hexdigest()[:10]}"


def fingerprint(frame: pd.DataFrame, dictionary: pd.DataFrame) -> str:
    """A hash of the data and the dictionary actually in use ('' when it cannot be computed: then nothing is stored)."""
    try:
        digest = hashlib.sha256()
        digest.update(json.dumps([[str(c), str(t)] for c, t in frame.dtypes.items()]).encode())
        digest.update(pd.util.hash_pandas_object(frame, index=False).values.tobytes())
        digest.update(dictionary.to_json(orient="split", default_handler=str).encode())
        return digest.hexdigest()
    except Exception:  # unhashable cell types, odd dictionaries: no fingerprint, no store
        logger.warning("ANSWER STORE | no fingerprint for this dataset; answers will not be stored")
        return ""


def _connect() -> sqlite3.Connection:
    path = _path()
    connection = sqlite3.connect(path, timeout=5)
    if path not in _ready:
        with _lock:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS answers ("
                "dataset_id TEXT NOT NULL, fingerprint TEXT NOT NULL, nquestion TEXT NOT NULL, pipeline TEXT NOT NULL, "
                "question TEXT NOT NULL, result_json TEXT NOT NULL, answer_id TEXT, created_at REAL NOT NULL, "
                "last_used_at REAL NOT NULL, hit_count INTEGER NOT NULL DEFAULT 0, calls INTEGER, tokens INTEGER, "
                "PRIMARY KEY (fingerprint, nquestion, pipeline))"
            )
            connection.execute("CREATE INDEX IF NOT EXISTS answers_answer_id ON answers (answer_id)")
            connection.commit()
            _ready.add(path)
    return connection


def _failed(action: str, exc: Exception) -> None:
    logger.warning("ANSWER STORE | %s failed (%s); continuing without the store", action, type(exc).__name__)


def lookup(fingerprint_: str, question: str, provider: str) -> dict | None:
    """The stored answer for this exact question: {result, created_at (ISO), answer_id, calls, tokens}, or None."""
    if not enabled() or not fingerprint_:
        return None
    try:
        connection = _connect()
        try:
            row = connection.execute(
                "SELECT result_json, created_at, answer_id, calls, tokens FROM answers "
                "WHERE fingerprint=? AND nquestion=? AND pipeline=?",
                (fingerprint_, normalize(question), pipeline_key(provider)),
            ).fetchone()
            if row is None:
                return None
            created = row[1]
            max_days = _int_setting("SECUREQUERY_ANSWER_STORE_MAX_DAYS", 30)
            if max_days and time.time() - created > max_days * 86_400:
                return None
            connection.execute(
                "UPDATE answers SET hit_count = hit_count + 1, last_used_at = ? "
                "WHERE fingerprint=? AND nquestion=? AND pipeline=?",
                (time.time(), fingerprint_, normalize(question), pipeline_key(provider)),
            )
            connection.commit()
            return {
                "result": json.loads(row[0]),
                "created_at": datetime.fromtimestamp(created, tz=timezone.utc).isoformat(),
                "answer_id": row[2], "calls": row[3], "tokens": row[4],
            }
        finally:
            connection.close()
    except Exception as exc:
        _failed("lookup", exc)
        return None


def store(dataset_id: str, fingerprint_: str, question: str, provider: str, result: dict, *,
          answer_id: str | None, calls: int | None = None, tokens: int | None = None) -> bool:
    """Keep a verified answer (replacing an older one for the same key); trims the store afterwards."""
    if not enabled() or not fingerprint_:
        return False
    try:
        now = time.time()
        connection = _connect()
        try:
            connection.execute(
                "INSERT OR REPLACE INTO answers (dataset_id, fingerprint, nquestion, pipeline, question, result_json, "
                "answer_id, created_at, last_used_at, hit_count, calls, tokens) VALUES (?,?,?,?,?,?,?,?,?,0,?,?)",
                (dataset_id, fingerprint_, normalize(question), pipeline_key(provider), question,
                 json.dumps(result, default=str), answer_id, now, now, calls, tokens),
            )
            # the dataset changed: its answers for other fingerprints can never match again
            connection.execute("DELETE FROM answers WHERE dataset_id=? AND fingerprint<>?", (dataset_id, fingerprint_))
            cap = _int_setting("SECUREQUERY_ANSWER_STORE_MAX_ENTRIES", 500)
            if cap:
                connection.execute(
                    "DELETE FROM answers WHERE rowid IN (SELECT rowid FROM answers ORDER BY last_used_at DESC "
                    "LIMIT -1 OFFSET ?)", (cap,))
            connection.commit()
            return True
        finally:
            connection.close()
    except Exception as exc:
        _failed("store", exc)
        return False


def delete_answer(answer_id: str) -> int:
    """Drop the stored answer that was shown under this id (a 'not right' rating); returns how many were removed."""
    if not enabled() or not answer_id:
        return 0
    try:
        connection = _connect()
        try:
            removed = connection.execute("DELETE FROM answers WHERE answer_id=?", (answer_id,)).rowcount
            connection.commit()
            return removed
        finally:
            connection.close()
    except Exception as exc:
        _failed("delete", exc)
        return 0
