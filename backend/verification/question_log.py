"""History of the questions clinicians ask: what was asked and how it ended, never the answer.

The question text can hold identifiers a clinician typed, so the log stays on the backend's own disk
(inside Azure for real data) and is git-ignored.
"""
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from sql_agent.state import FinalResult

_lock = threading.Lock()


def log_question(path: Path, *, dataset_id: str, question: str, result: FinalResult) -> None:
    cross = result.metadata.cross_check if result.metadata else None
    line = {
        "time": datetime.now(timezone.utc).isoformat(),
        "dataset_id": dataset_id,
        "question": question,
        "status": result.status,
        "cross_check": cross.status if cross else None,
        "rounds": cross.rounds if cross else 0,
        "task_type": result.task_type,
    }
    with _lock, path.open("a") as file:
        file.write(json.dumps(line) + "\n")
