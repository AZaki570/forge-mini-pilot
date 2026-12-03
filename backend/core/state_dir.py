"""Where the backend keeps the files it writes (saved answers, question history, reports, examples, the agent log).

By default they sit next to the code, as before. Setting SECUREQUERY_STATE_DIR moves them to one folder, which is how a
container keeps them on a mounted volume instead of in the image."""
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]


def state_path(name: str, default: Path | None = None) -> Path:
    """The path of a state file: inside SECUREQUERY_STATE_DIR when set (created if missing), else `default`, else the
    backend folder."""
    folder = os.getenv("SECUREQUERY_STATE_DIR", "").strip()
    if not folder:
        return default or BACKEND_DIR / name
    root = Path(folder).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    return root / name
