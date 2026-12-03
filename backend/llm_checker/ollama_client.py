"""Local Ollama adapter for the Checker's two-argument model interface."""

import json
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

try:
    from core import call_budget
except ImportError:  # pragma: no cover
    from backend.core import call_budget
from .agent import GENERATE, Candidate, SelfReview


def make_ollama_model(model_name: str = "qwen2.5-coder:3b"):
    """Returns a `call_model(system, user)` that asks a local Ollama model (/api/chat) and returns its JSON reply. Each call is counted against the question's call budget; the Candidate/SelfReview JSON schema is passed as `format`."""
    def call_model(system: str, user: str) -> str:
        call_budget.spend()  # counted against the question's model-call budget
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "format": (
                Candidate.model_json_schema() if system == GENERATE
                else SelfReview.model_json_schema()
            ),
            "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 2048},
        }
        request = Request(
            "http://127.0.0.1:11434/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        print(f"Calling local {model_name} ...", file=sys.stderr, flush=True)
        try:
            with urlopen(request, timeout=180) as response:
                result = json.load(response)
        except HTTPError as exc:
            print(
                f"Ollama returned HTTP {exc.code}. Check that the model is installed.",
                file=sys.stderr,
            )
            raise RuntimeError("Ollama request failed") from exc
        except (URLError, TimeoutError) as exc:
            print(f"Ollama error: {type(exc).__name__}: {exc!r}",
                file=sys.stderr, flush=True)
            print(
                "Ollama is unavailable or timed out. Check that Ollama is running.",
                file=sys.stderr,
            )
            raise RuntimeError("Ollama connection failed") from exc
        if not result.get("done") or result.get("done_reason") == "length":
            raise RuntimeError("Ollama response did not finish")
        content = result.get("message", {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("Ollama returned no response text")
        return content

    return call_model
