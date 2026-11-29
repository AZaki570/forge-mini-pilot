"""Test setup for backend/py_sandbox: puts backend, the repo root (for the `forge` package) and the helper folder on sys.path."""

import sys
from pathlib import Path

# backend/viz_agent/test -> backend
BACKEND_ROOT = Path(__file__).resolve().parents[2]

backend_str = str(BACKEND_ROOT)
if backend_str not in sys.path:
    sys.path.insert(0, backend_str)

# sql_agent (imported by the server side of py_sandbox) pulls in the repo-root `forge` package.
REPO_ROOT = str(Path(__file__).resolve().parents[3])
if REPO_ROOT not in sys.path:
    sys.path.append(REPO_ROOT)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sandbox_helpers
