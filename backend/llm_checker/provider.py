"""Select a model for the Checker command and benchmark."""

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

try:
    from question.understanding import UNDERSTAND_SYSTEM
except ImportError:  # pragma: no cover
    from backend.question.understanding import UNDERSTAND_SYSTEM
try:
    from core.shared_context import azure_max_completion_tokens, call_with_reasoning_retry
except ImportError:  # pragma: no cover
    from backend.core.shared_context import azure_max_completion_tokens, call_with_reasoning_retry
try:
    from core import azure_runtime
    from core import call_budget
except ImportError:  # pragma: no cover
    from backend.core import azure_runtime, call_budget
from .agent import Candidate, GENERATE, ModelCall, SelfReview

logger = logging.getLogger("forge.sql_agent")


def configure_model(override: str | None = None) -> tuple[str, str, ModelCall]:
    """Loads .env and returns (provider, model name, ModelCall) for the checker. CHECKER_PROVIDER is `ollama` or `azure`; azure needs CHECKER_AZURE_ENDPOINT, CHECKER_AZURE_API_KEY and CHECKER_AZURE_DEPLOYMENT, and raises when one is missing."""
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

    try:
        from openai import LengthFinishReasonError
    except ImportError:  # an older client library: a cut-off reply is then only seen through finish_reason
        class LengthFinishReasonError(Exception):
            pass

    base_url = endpoint if endpoint.endswith("/openai/v1") else f"{endpoint}/openai/v1"
    # The client's own retries are off: azure_runtime retries (Retry-After, one shared cool-down, cancellation).
    client = OpenAI(base_url=base_url, api_key=key, timeout=azure_runtime.request_timeout(), max_retries=0)

    def send(create, build, *, structured: bool = False):
        """One model request through the runtime: parameters the deployment refuses are left out, a busy service is
        retried, a reply the content filter cut short or a refusal ends as a typed error, usage is logged."""
        def once(dropped: frozenset[str]):
            completion = create(**build(dropped))
            azure_runtime.log_usage(getattr(completion, "usage", None))
            azure_runtime.raise_if_filtered(completion)
            if structured:
                message = completion.choices[0].message
                if getattr(message, "refusal", None):
                    raise azure_runtime.ModelRefused()
                if getattr(message, "parsed", None) is None and not azure_runtime.stopped_at_length(completion):
                    raise azure_runtime.ModelEmptyReply()  # asked once more by run_request, then reported
            return completion

        return azure_runtime.call_dropping_rejected(
            lambda dropped: azure_runtime.run_request(lambda: once(dropped), label="checker"))

    def call_model(system: str, user: str) -> str:
        call_budget.spend()  # one request against the question's model-call budget, before it is sent
        with azure_runtime.request_slot():  # at most SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS requests in flight
            return _call_model(system, user)

    def _call_model(system: str, user: str) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if "[structured reading] " in system:  # the question read as the small structured form
            try:
                from question.query_spec import spec_schema
            except ImportError:  # pragma: no cover
                from backend.question.query_spec import spec_schema

            def build_reading(dropped):
                extra = {} if "max_completion_tokens" in dropped else {"max_completion_tokens": 2048}
                return {"model": name, "messages": messages, "response_format": spec_schema(), **extra}

            parsed = send(client.chat.completions.parse, build_reading, structured=True)
            if parsed.choices[0].message.parsed is None:
                raise RuntimeError("The checker model did not return a structured reading.")
            return parsed.choices[0].message.parsed.model_dump_json()
        if system == UNDERSTAND_SYSTEM:  # a plain-text reading of the question, not a structured reply
            def build_plain(dropped):
                extra = {} if "max_completion_tokens" in dropped else {"max_completion_tokens": 600}
                return {"model": name, "messages": messages, **extra}

            plain = send(client.chat.completions.create, build_plain)
            return plain.choices[0].message.content or ""
        schema = Candidate if system == GENERATE else SelfReview

        def parse(effort: str | None, cap: int):
            # reasoning_effort is left out when AZURE_REASONING_EFFORT=off or the deployment rejected it; the reply cap
            # is AZURE_MAX_COMPLETION_TOKENS (default 8192; 4096 when it is switched off). A parameter the deployment
            # refused with a 400 is left out too.
            def build(dropped_now):
                request = {"model": name, "messages": messages, "response_format": schema}
                if "max_completion_tokens" not in dropped_now and "max_tokens" not in dropped_now:
                    request["max_completion_tokens"] = cap
                if effort and "reasoning_effort" not in dropped_now:
                    request["reasoning_effort"] = effort
                return request

            return send(client.chat.completions.parse, build, structured=True)

        cap = azure_max_completion_tokens() or 4096
        try:
            completion = call_with_reasoning_retry(lambda effort: parse(effort, cap))
            cut_off = getattr(completion.choices[0], "finish_reason", None) == "length"
        except LengthFinishReasonError:
            completion, cut_off = None, True
        if cut_off:
            # The cap counts hidden reasoning tokens. A reply that stopped at it is asked for once more with twice the room.
            call_budget.spend()
            logger.warning("AZURE | the checker reply hit the %s-token cap; asking once more with %s", cap, cap * 2)
            completion = call_with_reasoning_retry(lambda effort: parse(effort, cap * 2))
        reply = completion.choices[0].message.parsed
        if reply is None:
            raise RuntimeError("Azure did not return a structured Checker response.")
        return reply.model_dump_json()

    return provider, name, call_model
