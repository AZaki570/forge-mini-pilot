"""What makes a model request survive a real Azure OpenAI deployment: limits, retries and plain failure reasons.

The writer, the checker and up to three parts of a split question call the model at the same time, and an Azure
deployment has requests-per-minute and tokens-per-minute limits. This module is the one place that handles that:

* a process-wide cap on requests in flight (SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS, default 4, 0 = no cap), held for
  the whole request. After a 429 every other caller waits too (a shared cool-down) instead of piling on;
* a retry with exponential backoff and jitter for 429, 500/502/503/504, timeouts and dropped connections, honouring
  `retry-after-ms` and `Retry-After`. At most SECUREQUERY_MODEL_MAX_RETRIES retries (3) and SECUREQUERY_MODEL_RETRY_SECONDS
  (30) of waiting in total; a timeout is retried once. A retry is the same request: it is not counted again against the
  question's model-call budget, and a sleeping retry wakes up and stops when the question is cancelled;
* the parameters a deployment refuses with HTTP 400 (reasoning_effort, max_completion_tokens, temperature ...) are
  remembered and left out of every later request;
* the failures a person can act on become short typed errors (`ModelRateLimited`, `ContentFiltered`, ...) whose
  `user_message` is a sentence with no data in it, so a failed check reads "the AI service is rate limited" and not
  "RateLimitError";
* one `TOKENS | in= cached= out= reasoning=` line per request, with the provider's cached and reasoning counts, and the
  totals go to the question's budget, which writes one `COST | ...` line when the question ends.

Nothing here calls a model. The chat models (backend/sql_agent/agent.py) and the checker's direct client
(backend/llm_checker/provider.py) call into it.
"""
from __future__ import annotations

import email.utils
import logging
import os
import random
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, TypeVar

try:
    from core import call_budget
except ImportError:  # pragma: no cover - only when run as `backend.azure_runtime`
    from backend.core import call_budget

logger = logging.getLogger("forge.sql_agent")
T = TypeVar("T")

CONCURRENCY_ENV = "SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS"
RETRY_SECONDS_ENV = "SECUREQUERY_MODEL_RETRY_SECONDS"
MAX_RETRIES_ENV = "SECUREQUERY_MODEL_MAX_RETRIES"
TIMEOUT_ENV = "SECUREQUERY_MODEL_TIMEOUT_SECONDS"

DEFAULT_CONCURRENCY = 4
DEFAULT_RETRY_SECONDS = 30.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_TIMEOUT_SECONDS = 180.0
_OFF = {"0", "off", "none", "false", "no", "disabled", "unlimited"}

_SLICE = 0.2  # a waiting caller looks up from its sleep this often to see whether the question was cancelled

# Clock and sleep are module attributes so tests can drive time without waiting.
_clock: Callable[[], float] = time.monotonic
_sleep: Callable[[float], None] = time.sleep


# --- settings ---------------------------------------------------------------------------------------------------------


def _number(name: str, default: float) -> float | None:
    """A positive number from the environment; None when the setting is switched off (0 / off)."""
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in _OFF:
        return None
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else None


def max_concurrent_calls() -> int | None:
    """SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS: model requests in flight at once (default 4; 0 or off = no cap)."""
    value = _number(CONCURRENCY_ENV, DEFAULT_CONCURRENCY)
    return None if value is None else max(1, int(value))


def retry_seconds() -> float:
    """SECUREQUERY_MODEL_RETRY_SECONDS: the most time one request may spend waiting between retries (default 30;
    0 or off = never retry)."""
    return _number(RETRY_SECONDS_ENV, DEFAULT_RETRY_SECONDS) or 0.0


def max_retries() -> int:
    """SECUREQUERY_MODEL_MAX_RETRIES: retries per request (default 3; 0 or off = none)."""
    value = _number(MAX_RETRIES_ENV, DEFAULT_MAX_RETRIES)
    return 0 if value is None else int(value)


def request_timeout() -> float:
    """SECUREQUERY_MODEL_TIMEOUT_SECONDS: how long one request may take (default 180)."""
    return _number(TIMEOUT_ENV, DEFAULT_TIMEOUT_SECONDS) or DEFAULT_TIMEOUT_SECONDS


# --- cancellation and waiting -----------------------------------------------------------------------------------------


def raise_if_cancelled() -> None:
    """Stop when the question this thread works for was cancelled (the person who asked has gone away)."""
    budget = call_budget.current()
    if budget is not None and budget.cancelled:
        raise call_budget.BudgetExceeded(budget.limit or 0)


def wait(seconds: float) -> None:
    """Sleep for `seconds`, in short slices, waking up with BudgetExceeded as soon as the question is cancelled."""
    deadline = _clock() + max(0.0, seconds)
    while True:
        raise_if_cancelled()
        remaining = deadline - _clock()
        if remaining <= 0:
            return
        _sleep(min(_SLICE, remaining))


# --- the concurrency gate and the shared cool-down --------------------------------------------------------------------

_gate_lock = threading.Lock()
_semaphores: dict[int, threading.BoundedSemaphore] = {}
_held: dict[object, threading.BoundedSemaphore] = {}
_cooldown_until = 0.0


def _semaphore() -> threading.BoundedSemaphore | None:
    limit = max_concurrent_calls()
    if limit is None:
        return None
    with _gate_lock:
        return _semaphores.setdefault(limit, threading.BoundedSemaphore(limit))


def note_rate_limited(delay: float) -> None:
    """A 429 told us to back off: every other caller waits for the same time before it sends a request."""
    global _cooldown_until
    until = _clock() + min(max(delay, 0.0), retry_seconds())
    with _gate_lock:
        _cooldown_until = max(_cooldown_until, until)


def _wait_for_cooldown() -> None:
    while True:
        with _gate_lock:
            remaining = _cooldown_until - _clock()
        if remaining <= 0:
            return
        wait(min(remaining, _SLICE))


def acquire_slot(key: object | None = None) -> object | None:
    """Take a place among the requests in flight; returns the token to give back to `release_slot`. With no cap, or no
    `key` to find it again by, nothing is held. Waits for the shared cool-down first, and stops waiting (raising
    BudgetExceeded) when the question is cancelled."""
    _wait_for_cooldown()
    semaphore = _semaphore()
    if semaphore is None or key is None:
        return None
    while not semaphore.acquire(timeout=_SLICE):
        raise_if_cancelled()
    with _gate_lock:
        _held[key] = semaphore
    return key


def release_slot(token: object | None) -> None:
    """Give a place back. Never raises: it runs in the model's error and end callbacks."""
    if token is None:
        return
    with _gate_lock:
        semaphore = _held.pop(token, None)
    if semaphore is not None:
        try:
            semaphore.release()
        except ValueError:  # released twice
            pass


@contextmanager
def request_slot():
    """`with request_slot():` around one request made outside LangChain (the checker's direct client)."""
    token = acquire_slot(object())
    try:
        yield
    finally:
        release_slot(token)


def reset_state() -> None:
    """Forget the cool-down and the refused parameters (tests; a settings change)."""
    global _cooldown_until
    with _gate_lock:
        _cooldown_until = 0.0
        _semaphores.clear()
        _held.clear()
    reset_rejected()


# --- what went wrong --------------------------------------------------------------------------------------------------


class ModelServiceError(RuntimeError):
    """A model request that failed in a way a person can act on. `user_message` is one sentence with no data in it."""

    kind = "service"
    user_message = "The AI service could not answer this request."

    def __init__(self, message: str | None = None):
        super().__init__(message or self.user_message)


class ModelRateLimited(ModelServiceError):
    kind = "rate_limited"
    user_message = "The AI service is rate limited right now, so no answer could be produced. Please try again in a minute."


class ModelUnavailable(ModelServiceError):
    kind = "unavailable"
    user_message = "The AI service had a temporary error, so no answer could be produced. Please try again."


class ModelTimedOut(ModelServiceError):
    kind = "timeout"
    user_message = "The AI service took too long to respond, so no answer could be produced. Please try again."


class ModelUnreachable(ModelServiceError):
    kind = "connection"
    user_message = "The AI service could not be reached, so no answer could be produced. Please try again."


class ContentFiltered(ModelServiceError):
    kind = "content_filter"
    user_message = "The AI service's content filter blocked this request, so it could not be answered."


class ModelRefused(ModelServiceError):
    kind = "refused"
    user_message = "The model declined to answer this request."


class ModelEmptyReply(ModelServiceError):
    kind = "empty"
    user_message = "The model returned an empty reply."


class ModelQuotaUsedUp(ModelServiceError):
    kind = "quota"
    user_message = "The AI service quota is used up, so no answer could be produced."


_BY_KIND: dict[str, type[ModelServiceError]] = {
    cls.kind: cls for cls in (
        ModelRateLimited, ModelUnavailable, ModelTimedOut, ModelUnreachable, ContentFiltered, ModelRefused,
        ModelEmptyReply, ModelQuotaUsedUp,
    )
}
_RETRYABLE = {"rate_limited", "unavailable", "timeout", "connection", "empty"}


@dataclass(frozen=True)
class Failure:
    """A classified model-call failure: its kind, HTTP status and any Retry-After; `retryable` says whether backoff may
    be tried.
    """
    kind: str  # one of _BY_KIND, "length", "budget" or "permanent"
    status: int | None = None
    retry_after: float | None = None

    @property
    def retryable(self) -> bool:
        return self.kind in _RETRYABLE


def _status(error: BaseException) -> int | None:
    status = getattr(error, "status_code", None)
    if status is None:
        status = getattr(getattr(error, "response", None), "status_code", None)
    return status if isinstance(status, int) else None


def _names(error: BaseException) -> set[str]:
    return {cls.__name__ for cls in type(error).__mro__}


def retry_after_seconds(error: BaseException) -> float | None:
    """How long the service asks us to wait: `retry-after-ms` first, then `Retry-After` as seconds or a date."""
    headers = getattr(getattr(error, "response", None), "headers", None)
    if headers is None:
        return None

    def header(name: str):
        try:
            return headers.get(name)
        except Exception:  # an unusual headers object
            return None

    raw = header("retry-after-ms")
    if raw is not None:
        try:
            return max(0.0, float(raw) / 1000.0)
        except (TypeError, ValueError):
            pass
    raw = header("retry-after")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        when = email.utils.parsedate_to_datetime(str(raw))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def _is_content_filter(error: BaseException, status: int | None) -> bool:
    if "ContentFilterFinishReasonError" in _names(error) or isinstance(error, ContentFiltered):
        return True
    if "content filter being triggered" in str(error).lower():  # LangChain's AzureChatOpenAI raises a bare ValueError
        return True
    if status != 400:
        return False
    code = str(getattr(error, "code", "") or "").lower()
    text = str(error).lower()
    return (code == "content_filter" or "content_filter" in text or "responsibleaipolicyviolation" in text
            or "content management policy" in text)


_TIMEOUTS = {"APITimeoutError", "ReadTimeout", "ConnectTimeout", "WriteTimeout", "PoolTimeout", "TimeoutException",
             "TimeoutError"}
_CONNECTION = {"APIConnectionError", "ConnectError", "RemoteProtocolError", "ReadError", "WriteError", "NetworkError",
               "ConnectionError", "ConnectionResetError", "BrokenPipeError"}


def classify(error: BaseException) -> Failure:
    """What kind of failure this is and whether asking again could help."""
    if isinstance(error, ModelServiceError):
        return Failure(error.kind)
    if isinstance(error, call_budget.BudgetExceeded):
        return Failure("budget")
    status = _status(error)
    names = _names(error)
    if _is_content_filter(error, status):
        return Failure("content_filter", status)
    if "LengthFinishReasonError" in names:
        return Failure("length", status)
    if names & _TIMEOUTS:  # before the connection check: openai's timeout error is a kind of connection error
        return Failure("timeout", status)
    if names & _CONNECTION:
        return Failure("connection", status)
    if status == 429:
        if str(getattr(error, "code", "") or "").lower() == "insufficient_quota":
            return Failure("quota", status)
        return Failure("rate_limited", status, retry_after_seconds(error))
    if status == 408:
        return Failure("timeout", status)
    if status is not None and status >= 500:
        return Failure("unavailable", status, retry_after_seconds(error))
    return Failure("permanent", status)


def user_message(error: BaseException) -> str | None:
    """One sentence for the person who asked, for a failure they can act on; None for anything else."""
    cls = _BY_KIND.get(classify(error).kind)
    return cls.user_message if cls is not None else None


def service_error(error: BaseException, failure: Failure | None = None) -> ModelServiceError | None:
    """The typed error for a failure, or None when it is not one a person can act on."""
    if isinstance(error, ModelServiceError):
        return error
    cls = _BY_KIND.get((failure or classify(error)).kind)
    return cls() if cls is not None else None


# --- retries ---------------------------------------------------------------------------------------------------------


def _backoff(attempt: int, failure: Failure) -> float:
    """Seconds to wait before retry number `attempt` (1, 2, 3 ...): the service's own request if it made one, else
    exponential (1, 2, 4 s) with jitter."""
    if failure.retry_after is not None:
        return failure.retry_after + random.uniform(0.0, 0.25)
    return min(8.0, 2.0 ** (attempt - 1)) * random.uniform(0.75, 1.25)


def run_request(call: Callable[[], T], *, label: str = "model") -> T:
    """Run one model request with the retry policy above. `call` makes the request once; it is not counted again when it
    is repeated (the caller counted it before the first try). Failures a person can act on are re-raised as typed errors."""
    retries = 0
    timeouts = 0
    slept = 0.0
    while True:
        raise_if_cancelled()
        try:
            return call()
        except call_budget.BudgetExceeded:
            raise
        except Exception as error:
            failure = classify(error)
            if not failure.retryable:
                typed = service_error(error, failure)
                if typed is not None and typed is not error:
                    raise typed from error
                raise
            if failure.kind == "timeout":
                timeouts += 1
            retries += 1
            too_many = retries > max_retries() or (failure.kind == "timeout" and timeouts > 1) \
                or (failure.kind == "empty" and retries > 1)
            delay = 0.0 if failure.kind == "empty" else _backoff(retries, failure)
            if too_many or slept + delay > retry_seconds():
                typed = service_error(error, failure)
                logger.warning("AZURE | %s request failed (%s) and is not retried again after %s retries",
                               label, failure.kind, retries - 1)
                if typed is not None and typed is not error:
                    raise typed from error
                raise
            logger.warning("AZURE | %s request failed (%s%s); retry %s of %s in %.1f s", label, failure.kind,
                           f", HTTP {failure.status}" if failure.status else "", retries, max_retries(), delay)
            if failure.kind == "rate_limited":
                note_rate_limited(delay)
            wait(delay)
            slept += delay


# --- parameters a deployment refuses ---------------------------------------------------------------------------------

DROPPABLE = ("reasoning_effort", "max_completion_tokens", "max_tokens", "temperature", "top_p", "prompt_cache_key", "seed")
_REJECTED_RE = re.compile(r"unsupported (?:parameter|value):?\s*'([a-z_]+)'", re.IGNORECASE)
_rejected: set[str] = set()
_rejected_lock = threading.Lock()


def rejected_parameter(error: BaseException) -> str | None:
    """The request parameter an HTTP 400 says the deployment does not accept, when it names one we can leave out."""
    if _status(error) != 400:
        return None
    text = str(error)
    found = _REJECTED_RE.search(text)
    if found and found.group(1).lower() in DROPPABLE:
        return found.group(1).lower()
    param = str(getattr(error, "param", "") or "").lower()
    if param in DROPPABLE and ("unsupported" in text.lower() or "not supported" in text.lower()):
        return param
    lowered = text.lower()
    if "reasoning_effort" in lowered or "reasoning effort" in lowered:
        return "reasoning_effort"
    return None


def remember_rejected(name: str) -> None:
    """Remember that the deployment refused this request parameter (HTTP 400), so later requests leave it out."""
    with _rejected_lock:
        _rejected.add(name)
    if name == "reasoning_effort":
        try:
            from core.shared_context import remember_reasoning_rejected
        except ImportError:  # pragma: no cover
            from backend.core.shared_context import remember_reasoning_rejected
        remember_reasoning_rejected()
    logger.warning("AZURE | the deployment refused the %s parameter; it is left out of later requests", name)


def is_rejected(name: str) -> bool:
    """True when the deployment has refused this parameter before."""
    with _rejected_lock:
        if name in _rejected:
            return True
    if name == "reasoning_effort":
        try:
            from core.shared_context import reasoning_was_rejected
        except ImportError:  # pragma: no cover
            from backend.core.shared_context import reasoning_was_rejected
        return reasoning_was_rejected()
    return False


def rejected_parameters() -> frozenset[str]:
    with _rejected_lock:
        return frozenset(_rejected)


def reset_rejected() -> None:
    with _rejected_lock:
        _rejected.clear()


def call_dropping_rejected(call: Callable[[frozenset[str]], T]) -> T:
    """call(dropped) makes the request without the parameters in `dropped`. A 400 that names another parameter is
    remembered and the request is made again without it (at most a few times)."""
    for _ in range(len(DROPPABLE) + 1):
        dropped = rejected_parameters()
        try:
            return call(dropped)
        except Exception as error:
            name = rejected_parameter(error)
            if name is None or name in dropped or is_rejected(name):
                raise
            remember_rejected(name)
    return call(rejected_parameters())  # pragma: no cover - the loop above always returns or raises


# --- replies that arrive but are not an answer -----------------------------------------------------------------------


def _finish_reasons(result) -> list[str]:
    """The finish reasons of a LangChain result (`generations`) or an OpenAI completion (`choices`)."""
    reasons: list[str] = []
    for generation in getattr(result, "generations", None) or []:
        info = getattr(generation, "generation_info", None) or {}
        meta = getattr(getattr(generation, "message", None), "response_metadata", None) or {}
        reasons += [info.get("finish_reason"), meta.get("finish_reason")]
    for choice in getattr(result, "choices", None) or []:
        reasons.append(getattr(choice, "finish_reason", None))
    return [reason for reason in reasons if reason]


def raise_if_filtered(result) -> None:
    """An answer the content filter cut short is not an answer: stop with a typed error, do not try to parse it."""
    if "content_filter" in _finish_reasons(result):
        raise ContentFiltered()


def stopped_at_length(result) -> bool:
    return "length" in _finish_reasons(result)


# --- token accounting ------------------------------------------------------------------------------------------------


def log_tokens(input_tokens, cached, output_tokens, reasoning) -> None:
    """The per-request usage line (same format as before, with Azure's cached and reasoning counts) and the question's
    running totals."""
    logger.info("TOKENS | in=%s cached=%s out=%s reasoning=%s", input_tokens, cached or 0, output_tokens, reasoning or 0)
    call_budget.record_usage(input_tokens, cached, output_tokens, reasoning)


def _field(source, name):
    if source is None:
        return None
    if isinstance(source, dict):
        return source.get(name)
    return getattr(source, name, None)


def log_usage(usage) -> None:
    """Log an OpenAI `usage` object (or dict): prompt/completion tokens and the cached and reasoning details."""
    if usage is None:
        return
    prompt = _field(usage, "prompt_tokens")
    completion = _field(usage, "completion_tokens")
    if prompt is None and completion is None:
        return
    cached = _field(_field(usage, "prompt_tokens_details"), "cached_tokens") or 0
    reasoning = _field(_field(usage, "completion_tokens_details"), "reasoning_tokens") or 0
    log_tokens(prompt, cached, completion, reasoning)
