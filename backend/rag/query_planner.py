"""Question-to-evidence planning helpers for multi-source retrieval."""

from __future__ import annotations

import json
import re
from typing import Any

MAX_EVIDENCE_NEEDS = 8

QUERY_PLANNER_SYSTEM_PROMPT = """You turn a user's question into a short plan for searching source documents.

Create a separate search for each distinct fact the answer must establish, even when several facts appear in the same sentence. Split compound requests by their requested dimensions (for example, timing vs. meaning, preliminary vs. final result, or source variable vs. derived variable). Do not assume each sentence is a separate search, and do not split one idea just because it spans multiple sentences. Preserve important terms, names, variable identifiers, alternatives, and time relationships from the user's wording. Do not answer the question, add facts, or decide that only one source type matters: every search will look across both notebooks and research papers.

Return valid JSON only, using this shape: {\"evidence_needs\": [\"search query 1\", \"search query 2\"]}. Return one query when one evidence need is enough. Return no more than eight focused searches."""


def build_query_planner_prompt(question: str) -> str:
    return f"Plan evidence searches for this question.\n\n{question.strip()}"


def parse_evidence_needs(response: str, original_question: str) -> list[str]:
    """Parse a planner's JSON while falling back safely to the original query."""
    text = response.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    parsed: Any = None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}|\[.*\]", text, flags=re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
            except json.JSONDecodeError:
                parsed = None

    if isinstance(parsed, dict):
        raw_needs = parsed.get("evidence_needs", parsed.get("queries", []))
    elif isinstance(parsed, list):
        raw_needs = parsed
    else:
        raw_needs = []

    needs: list[str] = []
    seen: set[str] = set()
    if isinstance(raw_needs, list):
        for item in raw_needs:
            if isinstance(item, dict):
                item = item.get("query") or item.get("search_query") or item.get("need")
            if not isinstance(item, str):
                continue
            query = re.sub(r"\s+", " ", item).strip()
            key = query.casefold()
            if query and key not in seen:
                needs.append(query)
                seen.add(key)
            if len(needs) >= MAX_EVIDENCE_NEEDS:
                break

    return needs or [original_question.strip()]
