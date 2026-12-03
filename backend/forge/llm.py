"""One place that talks to an LLM. Local and Azure differ only in .env (see .env.example).

PROVIDER=azure     -> Azure OpenAI in the lab's HIPAA project. Required for real patient data.
PROVIDER=openai    -> OpenAI API. Synthetic data only.
PROVIDER=anthropic -> Anthropic API. Synthetic data only.
"""
import os

from dotenv import load_dotenv

load_dotenv()


def _require(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing {name}. Set it in .env (copy .env.example).")
    return value


def _first_env(*names: str) -> str | None:
    return next((os.getenv(name) for name in names if os.getenv(name)), None)


def _azure_settings() -> dict[str, str]:
    """Reads the team's AZURE_OPENAI_* names first, then the older names, same as the SQL agent."""
    names = {
        "endpoint": ("AZURE_OPENAI_ENDPOINT", "AZURE_ENDPOINT"),
        "api_key": ("AZURE_OPENAI_API_KEY", "API_KEY"),
        "deployment": ("AZURE_OPENAI_DEPLOYMENT", "MODEL"),
    }
    settings = {}
    for field, options in names.items():
        value = _first_env(*options)
        if not value:
            raise RuntimeError(f"Missing {options[0]}. Set it in .env (copy .env.example).")
        settings[field] = value
    settings["api_version"] = _first_env("AZURE_OPENAI_API_VERSION", "AZURE_API_VERSION") or "2024-12-01-preview"
    return settings


def call_llm(system_prompt: str, user_prompt: str) -> str:
    try:  # the per-question model-call budget lives in the backend; scripts that run without it are not limited
        from core import call_budget
    except ImportError:
        call_budget = None
    if call_budget is not None:
        call_budget.spend()
    provider = os.getenv("PROVIDER", "openai").lower()
    model = os.getenv("MODEL")

    if provider == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key=_require("API_KEY"))
        response = client.messages.create(
            model=model or "claude-sonnet-5-5",
            max_tokens=4000,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        return response.content[0].text

    if provider == "azure":
        from openai import AzureOpenAI
        azure = _azure_settings()
        client = AzureOpenAI(
            api_key=azure["api_key"],
            azure_endpoint=azure["endpoint"],
            api_version=azure["api_version"],
        )
        # On Azure, `model` is the deployment name, e.g. gpt-5.4-nano.
        response = client.chat.completions.create(
            model=azure["deployment"],
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            max_completion_tokens=10000,
        )
        return response.choices[0].message.content

    if provider != "openai":
        raise RuntimeError(f"Unknown PROVIDER '{provider}'. Use azure, openai or anthropic.")
    from openai import OpenAI
    client = OpenAI(api_key=_require("API_KEY"))
    response = client.chat.completions.create(
        model=model or "gpt-4o-mini",
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    return response.choices[0].message.content
