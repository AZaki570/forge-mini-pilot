"""The checker uses the same model provider the clinician selected for the SQL agent."""
from typing import Callable

from sql_agent.agent import create_chat_model


def checker_llm(model_provider: str) -> Callable[[str, str], str]:
    """A (system, user) -> text function. The model is created on first use, not here."""
    def call(system: str, user: str) -> str:
        content = create_chat_model(model_provider).invoke([("system", system), ("user", user)]).content
        if isinstance(content, str):
            return content
        return "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return call
