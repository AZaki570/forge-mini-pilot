import logging
import os
from pathlib import Path

PROMPT_PATH = Path(__file__).parent / "prompts" / "sql_agent.md"
AGENT_LOG_PATH = Path(__file__).parent / "agent.log"

MAX_GENERATION_ATTEMPTS = 3

# SQL generator token / tool budgets (per workflow generation attempt)
GENERATOR_TOOL_CALL_LIMIT = 6
GENERATOR_MODEL_CALL_LIMIT = 6
GENERATOR_MAX_GET_SCHEMA_CALLS = 1
GENERATOR_MAX_GET_DICTIONARY_CALLS = 1
GENERATOR_MAX_GET_COLUMN_INFO_CALLS = 3

GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_API_KEY_ENV = "GEMINI_API"

RATE_LIMITER_REQUESTS_PER_SECOND = 0.2
RATE_LIMITER_CHECK_EVERY_N_SECONDS = 0.1
RATE_LIMITER_MAX_BUCKET_SIZE = 1

LOGGER_NAME = "forge.sql_agent"


def setup_logging() -> logging.Logger:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        handlers=[
            logging.FileHandler(AGENT_LOG_PATH),
            logging.StreamHandler(),
        ],
    )
    return logging.getLogger(LOGGER_NAME)


def get_gemini_api_key() -> str | None:
    return os.getenv(GEMINI_API_KEY_ENV)


logger = setup_logging()
