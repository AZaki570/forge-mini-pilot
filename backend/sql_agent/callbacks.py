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
