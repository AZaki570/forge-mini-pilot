"""Mini pilot: plain English question -> LLM writes pandas -> run it -> answer.

Usage:
    python pilot.py "How many patients were ventilated?"

Pick a provider in .env (see .env.example):
    PROVIDER=openai | anthropic | azure | llama_cpp
"""
import os
import re
import sys

import pandas as pd
from dotenv import load_dotenv

load_dotenv()

DATA_PATH = "data/icu_synthetic_patient_days.csv"
DICTIONARY_PATH = "data/data_dictionary.csv"
LLAMA_CPP_DEFAULT_BASE_URL = "http://127.0.0.1:9931/v1"
LLAMA_CPP_DEFAULT_MODEL = "ggml-org/gemma-4-E2B-it-GGUF:Q8_0"

SYSTEM_PROMPT = """You are a careful clinical data analyst. You answer questions about a pandas
DataFrame called `df` by writing Python code.

Rules:
- Each row is ONE patient on ONE ICU day. Columns with level Patient or Visit repeat on every row.
- For questions about patients, deduplicate or group by patient_id first. Only count rows when the
  question is about days.
- Blank (NaN) lab values mean the test was not drawn. Never fill them with 0. Say how many were excluded
  if it matters.
- Use the data dictionary to map clinical words (e.g. "pressors", "MAP") to column names.
- Write one ```python code block. Do not read files; `df` and `pd` already exist.
- Store the final answer in a variable called `answer` (a number or short string).
"""


def load_data():
    df = pd.read_csv(DATA_PATH)
    dictionary = pd.read_csv(DICTIONARY_PATH)
    return df, dictionary


def build_prompt(question, df, dictionary):
    dictionary_text = dictionary.to_csv(index=False)
    sample_rows = df.head(3).to_csv(index=False)
    return (
        f"DATA DICTIONARY:\n{dictionary_text}\n"
        f"FIRST 3 ROWS OF df:\n{sample_rows}\n"
        f"QUESTION: {question}"
    )


def call_llm(user_prompt):
    provider = os.getenv("PROVIDER", "openai").lower()
    model = os.getenv("MODEL")

    if provider == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key=os.getenv("API_KEY"))
        response = client.messages.create(
            model=model or "claude-sonnet-5-5",
            max_tokens=2000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_prompt}],
        )
        return response.content[0].text

    if provider == "azure":
        from openai import AzureOpenAI
        deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT") or model
        client = AzureOpenAI(
            api_key=os.getenv("AZURE_OPENAI_API_KEY") or os.getenv("API_KEY"),
            azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT") or os.getenv("AZURE_ENDPOINT"),
            api_version=(
                os.getenv("AZURE_OPENAI_API_VERSION")
                or os.getenv("AZURE_API_VERSION", "2024-12-01-preview")
            ),
        )
    elif provider == "llama_cpp":
        from openai import OpenAI
        deployment = os.getenv("LLAMA_CPP_MODEL", LLAMA_CPP_DEFAULT_MODEL)
        base_url = os.getenv("LLAMA_CPP_BASE_URL", LLAMA_CPP_DEFAULT_BASE_URL).rstrip("/")
        if not base_url.endswith("/v1"):
            base_url = f"{base_url}/v1"
        client = OpenAI(
            api_key=os.getenv("LLAMA_CPP_API_KEY", "local"),
            base_url=base_url,
        )
    else:
        from openai import OpenAI
        client = OpenAI(api_key=os.getenv("API_KEY"))

    response = client.chat.completions.create(
        model=(deployment if provider in {"azure", "llama_cpp"} else model)
        or "gpt-4o-mini",
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    )
    return response.choices[0].message.content


def extract_code(llm_text):
    code_match = re.search(r"```(?:python)?\n(.*?)```", llm_text, re.DOTALL)
    return code_match.group(1).strip() if code_match else llm_text.strip()


def run_code(code, df):
    scope = {"df": df.copy(), "pd": pd}
    try:
        exec(code, scope)
        return scope.get("answer", "ERROR: no `answer` variable")
    except Exception as error:
        return f"ERROR: {type(error).__name__}: {error}"


def ask(question):
    df, dictionary = load_data()
    llm_text = call_llm(build_prompt(question, df, dictionary))
    code = extract_code(llm_text)
    return run_code(code, df), code


if __name__ == "__main__":
    user_question = " ".join(sys.argv[1:]) or "How many patients were ventilated?"
    answer, code = ask(user_question)
    print(f"CODE:\n{code}\n\nANSWER: {answer}")
