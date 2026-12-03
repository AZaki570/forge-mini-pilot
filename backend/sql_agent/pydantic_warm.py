"""Build the openai response models once, before two threads can ask for them at the same time.

Some openai response classes (for example `ChatCompletionMessage`) are not fully built when they are imported:
pydantic finishes them the first time they are used. Two questions (or the writer and the checker) can be the first
users in the same moment, and one of them then sees `type object 'ChatCompletionMessage' has no attribute
'__pydantic_core_schema__'` for a short while, which fails that single model call. Building every such class up front,
under one lock, removes the window; `retry_after_build_race` is the net for the rare case that still gets through.
"""
from __future__ import annotations

import inspect
import threading
from typing import Callable, TypeVar

from .config import logger

T = TypeVar("T")
_LOCK = threading.Lock()
_BUILT = False
_MARK = "__pydantic_core_schema__"


def warm_openai_models(force: bool = False) -> int:
    """Finish every incomplete pydantic class in openai.types.chat. Returns how many were built (0 when already done)."""
    global _BUILT
    with _LOCK:
        if _BUILT and not force:
            return 0
        built = 0
        try:
            from pydantic import BaseModel
            import openai.types.chat as chat
            import openai.types.chat.parsed_chat_completion as parsed

            for module in (chat, parsed):
                for obj in list(vars(module).values()):
                    if inspect.isclass(obj) and issubclass(obj, BaseModel) and not obj.__pydantic_complete__:
                        try:
                            obj.model_rebuild()
                            built += 1
                        except Exception:  # a class that cannot be built is left as it was
                            continue
        except Exception:  # openai is not installed or is a different version: nothing to warm
            logger.debug("PYDANTIC WARM | skipped", exc_info=True)
        _BUILT = True
        return built


def is_build_race(error: BaseException) -> bool:
    """True for the intermittent 'has no attribute __pydantic_core_schema__' error."""
    return isinstance(error, AttributeError) and _MARK in str(error)


def retry_after_build_race(call: Callable[[], T]) -> T:
    """Run call(); if it fails with the build race, finish the models and run it once more."""
    try:
        return call()
    except AttributeError as error:
        if not is_build_race(error):
            raise
        logger.warning("MODEL ERROR | %s (built the openai models and retrying once)", error)
        warm_openai_models(force=True)
        return call()
