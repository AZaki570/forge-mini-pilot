"""Select a model for the Checker command and benchmark."""

import os
from pathlib import Path

from dotenv import load_dotenv

from .agent import Candidate, GENERATE, ModelCall, SelfReview


def configure_model(override: str | None = None) -> tuple[str, str, ModelCall]:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    provider = os.getenv("CHECKER_PROVIDER", "ollama").strip().lower()
    if provider == "ollama":
        from .ollama_client import make_ollama_model

        name = override or os.getenv("CHECKER_OLLAMA_MODEL") or "qwen2.5-coder:3b"
        return provider, name, make_ollama_model(name)
    if provider != "azure":
        raise ValueError("CHECKER_PROVIDER must be ollama or azure.")

    endpoint = os.getenv("CHECKER_AZURE_ENDPOINT", "").strip().rstrip("/")
    key = os.getenv("CHECKER_AZURE_API_KEY", "").strip()
    name = (override or os.getenv("CHECKER_AZURE_DEPLOYMENT", "")).strip()
    missing = [
        setting for setting, value in (
            ("CHECKER_AZURE_ENDPOINT", endpoint),
            ("CHECKER_AZURE_API_KEY", key),
            ("CHECKER_AZURE_DEPLOYMENT", name),
        ) if not value
    ]
    if missing:
        raise ValueError("Set these Azure values in .env: " + ", ".join(missing))

    from openai import OpenAI

    base_url = endpoint if endpoint.endswith("/openai/v1") else f"{endpoint}/openai/v1"
    client = OpenAI(base_url=base_url, api_key=key, timeout=180)

    def call_model(system: str, user: str) -> str:
        schema = Candidate if system == GENERATE else SelfReview
        completion = client.chat.completions.parse(
            model=name,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            response_format=schema,
            max_completion_tokens=4096,
        )
        reply = completion.choices[0].message.parsed
        if reply is None:
            raise RuntimeError("Azure did not return a structured Checker response.")
        return reply.model_dump_json()

    return provider, name, call_model
