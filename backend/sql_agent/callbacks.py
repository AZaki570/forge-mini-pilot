"""LangChain callbacks: the call-budget and concurrency guard, a tool/model error logger and a token-usage logger."""
from langchain_core.callbacks import BaseCallbackHandler

try:
    from core import azure_runtime
    from core import call_budget
except ImportError:  # pragma: no cover - only when run as `backend.sql_agent`
    from backend.core import azure_runtime, call_budget

from .config import logger


class BudgetGuard(BaseCallbackHandler):
    """Counts every chat-model request against the question's budget (backend/core/call_budget.py) and refuses the one that
    would go over, before it is sent. It sits on every chat model, so the writer's agent loop, the question reading, the
    form, the checker and the chart agent are all counted at one place. `raise_error` makes LangChain pass the refusal
    on instead of logging it and carrying on.

    It is also where a request takes its place among the requests in flight (backend/core/azure_runtime.py: at most
    SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS at once, with a shared cool-down after a 429) and gives it back when the
    request ends or fails."""

    raise_error = True
    run_inline = True  # run in the calling thread so the question's context variable is visible

    def on_chat_model_start(self, serialized, messages, *, run_id=None, **kwargs):
        call_budget.spend()
        azure_runtime.acquire_slot(run_id)

    def on_llm_start(self, serialized, prompts, *, run_id=None, **kwargs):
        call_budget.spend()
        azure_runtime.acquire_slot(run_id)

    def on_llm_end(self, response, *, run_id=None, **kwargs):
        azure_runtime.release_slot(run_id)

    def on_llm_error(self, error, *, run_id=None, **kwargs):
        azure_runtime.release_slot(run_id)


class AgentLogger(BaseCallbackHandler):
    """Logs tool starts, ends and errors, and model errors, to the agent log."""
    def on_tool_start(self, serialized, input_str, **kwargs):
        tool_name = serialized.get("name", "unknown")
        logger.info("TOOL START | %s", tool_name)

    def on_tool_end(self, output, **kwargs):
        logger.info("TOOL END | completed")

    def on_tool_error(self, error, **kwargs):
        logger.error("TOOL ERROR | %s", error)

    def on_llm_error(self, error, **kwargs):
        logger.error("MODEL ERROR | %s", error)


class UsageLogger(BaseCallbackHandler):
    """Logs token use per model call, including how many input tokens came from the provider's prompt cache and how many
    output tokens were hidden reasoning (Azure reports both), and adds them to the question's totals."""

    def on_llm_end(self, response, **kwargs):
        """Log tokens (input, cached, output, reasoning) for each reply and add them to the question's cost totals."""
        logged = False
        for generations in response.generations:
            for generation in generations:
                usage = getattr(getattr(generation, "message", None), "usage_metadata", None) or {}
                if not usage:
                    continue
                details = usage.get("input_token_details") or {}
                reasoning = (usage.get("output_token_details") or {}).get("reasoning", 0)
                azure_runtime.log_tokens(
                    usage.get("input_tokens"), details.get("cache_read", 0), usage.get("output_tokens"), reasoning,
                )
                logged = True
        if not logged:  # a reply without per-message usage: fall back to the provider's own totals
            azure_runtime.log_usage((getattr(response, "llm_output", None) or {}).get("token_usage"))
