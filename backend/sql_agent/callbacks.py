from langchain_core.callbacks import BaseCallbackHandler

from .config import logger


class AgentLogger(BaseCallbackHandler):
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
    """Logs token use per model call, including how many input tokens came from the provider's prompt cache."""

    def on_llm_end(self, response, **kwargs):
        for generations in response.generations:
            for generation in generations:
                usage = getattr(getattr(generation, "message", None), "usage_metadata", None) or {}
                if not usage:
                    continue
                details = usage.get("input_token_details") or {}
                reasoning = (usage.get("output_token_details") or {}).get("reasoning", 0)
                logger.info(
                    "TOKENS | in=%s cached=%s out=%s reasoning=%s",
                    usage.get("input_tokens"), details.get("cache_read", 0), usage.get("output_tokens"), reasoning,
                )
