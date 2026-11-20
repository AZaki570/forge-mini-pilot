import sys
from pathlib import Path

# backend/verification/test -> backend
BACKEND_ROOT = Path(__file__).resolve().parents[2]

backend_str = str(BACKEND_ROOT)
if backend_str not in sys.path:
    sys.path.insert(0, backend_str)
