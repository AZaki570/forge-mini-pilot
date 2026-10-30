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


def call_llm(system_prompt: str, user_prompt: str) -> str:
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
        client = AzureOpenAI(
            api_key=_require("API_KEY"),
            azure_endpoint=_require("AZURE_ENDPOINT"),
            api_version=os.getenv("AZURE_API_VERSION", "2024-12-01-preview"),
        )
        # On Azure, `model` is the deployment name, e.g. gpt-5.4-nano.
        response = client.chat.completions.create(
            model=_require("MODEL"),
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
