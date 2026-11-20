"""Optional written notes about the dataset (for example a summary of the CarpeDiem paper).

Set DATASET_NOTES_PATH to a plain-text file written by a person. Never put patient rows in it.
Both agents get the same notes, capped so they can't crowd out the data description.
"""
import os
from pathlib import Path

MAX_NOTES_CHARS = 4_000


def dataset_notes() -> str | None:
    """The notes text, or None when no notes file is configured or it can't be read."""
    path = os.getenv("DATASET_NOTES_PATH")
    if not path:
        return None
    try:
        text = Path(path).read_text().strip()
    except OSError:
        return None
    return text[:MAX_NOTES_CHARS] or None
