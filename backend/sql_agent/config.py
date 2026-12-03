"""Writer settings: paths, retry limits, the log tag carried per question, and logging setup."""
import contextvars
import copy
import logging
import os
import secrets
from contextlib import contextmanager
from pathlib import Path

from core.state_dir import state_path

PROMPT_PATH = Path(__file__).parent / "prompts" / "sql_agent.md"
AGENT_LOG_PATH = state_path("agent.log", default=Path(__file__).parent / "agent.log")

MAX_GENERATION_ATTEMPTS = 3

# Structured output may need one correction call for malformed model output. A loop that keeps getting the same bad reply
# (the model is run at temperature 0, so it repeats itself) only burns tokens: every extra call re-sends the growing
# conversation. After this many calls the workflow asks for the structured reply directly instead.
def _generator_call_limit() -> int:
    """Model calls the generator loop may spend. One: the loop makes its single call, and a reply that is not a valid
    structured answer goes straight to the direct capped call instead of the framework re-asking (a model run at
    temperature 0 repeats itself, so every re-ask costs the whole conversation again). Raise it to allow re-asks."""
    try:
        return max(1, int(os.getenv("SECUREQUERY_GENERATOR_CALL_LIMIT", "1")))
    except ValueError:
        return 1


GENERATOR_MODEL_CALL_LIMIT = _generator_call_limit()

GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_API_KEY_ENV = "GEMINI_API"

RATE_LIMITER_REQUESTS_PER_SECOND = 0.2
RATE_LIMITER_CHECK_EVERY_N_SECONDS = 0.1
RATE_LIMITER_MAX_BUCKET_SIZE = 1

LOGGER_NAME = "forge.sql_agent"


# Several questions run at once (the parts of a split question, two users), and their lines interleave in one log. A
# short tag per question, carried in a context variable, is printed right after the level so one question's lines (and
# its tokens) can be picked out: `2026-11-25 14:53:05,120 | INFO [a1b2c3] | WORKFLOW START`. Outside a question the
# line is exactly as before. A thread started with contextvars.copy_context() (call_budget.bind) keeps the tag.
request_tag: contextvars.ContextVar[str] = contextvars.ContextVar("sql_agent_request_tag", default="")


def new_request_tag(parent: str = "") -> str:
    """A fresh 6-hex tag, or `<parent>.<2 hex>` for a part of the question that `parent` names."""
    return f"{parent}.{secrets.token_hex(1)}" if parent else secrets.token_hex(3)


@contextmanager
def use_request_tag(tag: str):
    """Run the block with `tag` as the current question's log tag."""
    token = request_tag.set(tag)
    try:
        yield tag
    finally:
        request_tag.reset(token)


class TaggedFormatter(logging.Formatter):
    """The usual line, with `[tag]` after the level when the current question has one."""

    def format(self, record: logging.LogRecord) -> str:
        """Format a log line, adding the question's `[tag]` after the level when one is set."""
        tag = request_tag.get()
        if not tag:
            return super().format(record)
        tagged = copy.copy(record)  # the same record also goes to the other handler
        tagged.levelname = f"{record.levelname} [{tag}]"
        return super().format(tagged)


LOG_FORMAT = "%(asctime)s | %(levelname)s | %(message)s"


def setup_logging() -> logging.Logger:
    """Set up logging to agent.log and the console, each line tagged with the current question's tag, and return the writer's logger."""
    handlers = [logging.FileHandler(AGENT_LOG_PATH), logging.StreamHandler()]
    for handler in handlers:
        handler.setFormatter(TaggedFormatter(LOG_FORMAT))
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, handlers=handlers)
    return logging.getLogger(LOGGER_NAME)


def get_gemini_api_key() -> str | None:
    return os.getenv(GEMINI_API_KEY_ENV)


logger = setup_logging()
