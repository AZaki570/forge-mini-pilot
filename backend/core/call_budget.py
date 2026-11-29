"""A cap on how many model requests one question may make, across both agents and every round.

A question that keeps failing re-runs the writer and the checker for up to three rounds, each with several attempts,
review calls and a question reading, which adds up to 25 to 30 model calls. This counts every request at the point it is
about to be made and stops the question when the budget is used up, so a failing question cannot spend without limit.

Use:  with question_budget():   # once per question, around the whole run (default limit SECUREQUERY_MAX_MODEL_CALLS, 24)
          ...                   # every model request calls spend() first (the chat models do it through BudgetGuard)

The budget lives in a context variable. A thread started for the question must run in a copy of the caller's context to
share it: submit work with `bind(fn)` (or `contextvars.copy_context().run`). Without a budget in the context, spend()
does nothing, so tests and one-off scripts are not limited.
"""
from __future__ import annotations

import contextvars
import logging
import os
import threading
from contextlib import contextmanager
from typing import Callable

MAX_CALLS_ENV = "SECUREQUERY_MAX_MODEL_CALLS"
DEFAULT_LIMIT = 24
MAX_CALLS_SPLIT_ENV = "SECUREQUERY_MAX_MODEL_CALLS_SPLIT"
DEFAULT_SPLIT_LIMIT = 40  # one budget for a whole split question, shared by its parts
PART_FLOOR = 8  # calls each part may always make, so one part cannot starve another
_UNLIMITED = {"0", "off", "none", "false", "no", "unlimited"}

# One sentence for the person asking; it names no settings, SQL or values.
BUDGET_MESSAGE = "The question needed more model calls than allowed, so no checked answer is shown."

logger = logging.getLogger("forge.sql_agent")


class BudgetExceeded(RuntimeError):
    """Raised before a model request that would go over the question's budget."""

    def __init__(self, limit: int):
        super().__init__(f"The model call budget for this question was used up ({limit} calls).")
        self.limit = limit


class Budget:
    """A thread-safe counter shared by every thread working on one question."""

    def __init__(self, limit: int | None, parent: "Budget | None" = None):
        self.limit = limit  # None = unlimited
        self.used = 0
        self.tripped = False
        self._cancelled = False
        self.parent = parent  # a budget started inside another one still stops when the outer question is cancelled
        self._lock = threading.Lock()
        self.memo: dict = {}  # per-question answers to requests that would otherwise be repeated
        self.parts: dict[str, int] = {}  # a split question: calls made so far by each part (each keeps a floor)
        # What the question cost (this budget and every part below it): requests, then the tokens the provider reported.
        self.total_calls = 0
        self.tokens = {"in": 0, "cached": 0, "out": 0, "reasoning": 0}

    @property
    def cancelled(self) -> bool:
        """True when this budget, or any budget it was started inside, has been cancelled (the client left)."""
        budget: Budget | None = self
        while budget is not None:
            if budget._cancelled:
                return True
            budget = budget.parent
        return False

    def cancel(self) -> None:
        """Stop the question: every later request is refused. Used when the person who asked has gone away, so a run
        nobody is waiting for stops spending tokens."""
        with self._lock:
            if not self._cancelled:
                logger.info("CALL BUDGET | cancelled after %s model calls (the client left)", self.used)
            self._cancelled = True
            self.tripped = True

    def begin_split(self, names: list[str]) -> None:
        """The question splits into parts that share this budget: raise the total to the split limit and let each part
        keep a floor of calls (first come first served above it)."""
        with self._lock:
            split_limit = configured_split_limit()
            if self.limit is not None:
                self.limit = split_limit if split_limit is None else max(self.limit, split_limit)
            self.tripped = False  # a question that ran out of calls before splitting may still answer its parts
            self.parts = {name: 0 for name in names}

    def _allowed(self, count: int, part: str | None) -> bool:
        if self.limit is None:
            return True
        if self.used + count > self.limit:
            return False
        if part not in self.parts:
            # the question itself must leave every part its floor
            reserved = sum(max(0, PART_FLOOR - used) for used in self.parts.values())
            return self.used + count + reserved <= self.limit
        if self.parts[part] + count <= PART_FLOOR:
            return True  # inside its own floor: always allowed while the total holds
        others = sum(max(0, PART_FLOOR - used) for name, used in self.parts.items() if name != part)
        return self.used + count + others <= self.limit

    def spend(self, count: int = 1) -> None:
        """Count `count` model requests against the budget. Raises BudgetExceeded when the question is cancelled or the
        request would go over the total, or over what the other parts of a split question are still entitled to.
        """
        part = _part.get()
        with self._lock:
            if self.cancelled:
                raise BudgetExceeded(self.limit or 0)
            if not self._allowed(count, part):
                first = not self.tripped
                self.tripped = True
            else:
                self.used += count
                if part in self.parts:
                    self.parts[part] += count
                self._add_calls(count)
                return
        if first:
            logger.warning("CALL BUDGET | exhausted after %s of %s model calls; no more requests for this question",
                           self.used, self.limit)
        raise BudgetExceeded(self.limit)


    def _add_calls(self, count: int) -> None:
        """Count a request here and in every budget above (a split question's total includes its parts)."""
        budget: Budget | None = self
        while budget is not None:
            budget.total_calls += count
            budget = budget.parent

    def record_usage(self, input_tokens, cached, output_tokens, reasoning) -> None:
        """Add one request's reported tokens to this budget and every budget above it (so a split question's total
        includes its parts).
        """
        values = {"in": input_tokens, "cached": cached, "out": output_tokens, "reasoning": reasoning}
        budget: Budget | None = self
        while budget is not None:
            with budget._lock:
                for key, value in values.items():
                    budget.tokens[key] += int(value or 0)
            budget = budget.parent

    def cost_line(self) -> str:
        """The one-line summary (`COST | calls=.. in=.. cached=.. out=.. reasoning=..`) logged when a question ends.
        """
        return "COST | calls=%s in=%s cached=%s out=%s reasoning=%s" % (
            self.total_calls, self.tokens["in"], self.tokens["cached"], self.tokens["out"], self.tokens["reasoning"])


# Context variables, not globals: each question (and each thread that runs inside a copy of its context, see bind) sees
# its own budget, stop event and split-part name.
_current: contextvars.ContextVar[Budget | None] = contextvars.ContextVar("question_call_budget", default=None)
_stop: contextvars.ContextVar[threading.Event | None] = contextvars.ContextVar("question_call_budget_stop", default=None)
_part: contextvars.ContextVar[str | None] = contextvars.ContextVar("question_call_budget_part", default=None)


def configured_limit() -> int | None:
    """SECUREQUERY_MAX_MODEL_CALLS: a whole number (default 24); 0, off or unlimited means no limit."""
    raw = os.getenv(MAX_CALLS_ENV, "").strip().lower()
    if not raw:
        return DEFAULT_LIMIT
    if raw in _UNLIMITED:
        return None
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_LIMIT
    return value if value > 0 else None


def configured_split_limit() -> int | None:
    """SECUREQUERY_MAX_MODEL_CALLS_SPLIT: the total for a question that splits into parts (default 40; 0 or off = none)."""
    raw = os.getenv(MAX_CALLS_SPLIT_ENV, "").strip().lower()
    if not raw:
        return DEFAULT_SPLIT_LIMIT
    if raw in _UNLIMITED:
        return None
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_SPLIT_LIMIT
    return value if value > 0 else None


@contextmanager
def part(name: str):
    """Mark the calls made inside as one part of a split question (its floor is counted against `name`)."""
    token = _part.set(name)
    try:
        yield
    finally:
        _part.reset(token)


def begin_split(count: int) -> list[str]:
    """Called once when a question splits into `count` parts: they share the question's budget. Returns the part names."""
    names = [f"p{i}" for i in range(count)]
    budget = _current.get()
    if budget is not None:
        budget.begin_split(names)
    return names


@contextmanager
def question_budget(limit: int | None = None, *, share: bool = True):
    """Start the model-call budget for one question. `limit` overrides the setting (0 means unlimited). When a budget is
    already active in this context and `share` is true (the default), it is reused, so a question's parts or a retried
    question count against one budget instead of starting over."""
    existing = _current.get()
    if existing is not None and share:
        yield existing
        return
    if limit is None:
        resolved = configured_limit()
    else:
        resolved = limit if limit > 0 else None
    budget = Budget(resolved, parent=existing)
    token = _current.set(budget)
    try:
        yield budget
    finally:
        _current.reset(token)
        if budget.total_calls or any(budget.tokens.values()):
            logger.info(budget.cost_line())  # one line per question (and per part) for tuning the settings later


def current() -> Budget | None:
    """The budget of the question running in this context, or None outside a question."""
    return _current.get()


@contextmanager
def stoppable(event: threading.Event):
    """Model requests made inside are refused once `event` is set (one side of a check whose answer is no longer needed)."""
    token = _stop.set(event)
    try:
        yield
    finally:
        _stop.reset(token)


def memo() -> dict:
    """What this question has already worked out (a routing verdict, a form reply), so a retry, a part or a rerun never
    pays for the same request twice. Without a budget there is no question to remember, so the dict is a throwaway."""
    budget = _current.get()
    return budget.memo if budget is not None else {}


def spend(count: int = 1) -> None:
    """Count one model request; raises BudgetExceeded when the question has used up its budget. No-op without one."""
    stop = _stop.get()
    if stop is not None and stop.is_set():
        raise BudgetExceeded(0)
    budget = _current.get()
    if budget is not None:
        budget.spend(count)


def record_usage(input_tokens, cached=0, output_tokens=0, reasoning=0) -> None:
    """Add one request's tokens to the question's totals (no-op without a budget)."""
    budget = _current.get()
    if budget is not None:
        budget.record_usage(input_tokens, cached, output_tokens, reasoning)


def exhausted() -> bool:
    """True once the budget has refused a request (so a loop should stop trying)."""
    budget = _current.get()
    return bool(budget is not None and budget.tripped)


def bind(function: Callable) -> Callable:
    """The function, set to run in a copy of the caller's context so a worker thread sees the same budget."""
    context = contextvars.copy_context()

    def run(*args, **kwargs):
        # a Context can only be entered by one thread at a time, so each call runs in its own copy of the snapshot
        return context.copy().run(function, *args, **kwargs)

    return run
