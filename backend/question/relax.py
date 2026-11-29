"""Splitting a question when one of its rules leaves nothing to show.

"... Only include categories with at least five qualifying patients, and rank them by mortality" asks for two things: the
comparison, and a minimum group size. On a small cohort no group may reach the minimum, so the whole answer is empty
even though the comparison itself can be made. When that happens the question is asked again without the minimum, and
the person is told what was dropped and why. Plain text surgery on the question: no model is involved.
"""
from __future__ import annotations

import re

_NUMBER_WORDS = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|fifty|hundred)"
_MINIMUM_CLAUSE = re.compile(
    r"(?:only\s+includ(?:e|ing)|includ(?:e|ing)\s+only|only\s+keep(?:ing)?|keep(?:ing)?\s+only|only\s+show(?:ing)?|show(?:ing)?\s+only|exclude\s+(?:any\s+)?\w+\s+with\s+fewer\s+than|"
    r"restrict(?:ed)?\s+to|limit(?:ed)?\s+to)"
    r"[^,.;]*?\b(?:at\s+least|a\s+minimum\s+of|minimum\s+of|no\s+fewer\s+than|more\s+than|fewer\s+than)\s+"
    rf"{_NUMBER_WORDS}\s+(?:\w+\s+)?(?:patients?|subjects?|cases?|stays?|people)\b[^,.;]*(?:,\s*(?:and|then)\s+|,\s*|\s+and\s+|\s+then\s+)?",
    re.IGNORECASE,
)


def drop_minimum_size_rule(question: str) -> tuple[str, str] | None:
    """The question without its minimum-group-size clause, and that clause as written, or None when it has none."""
    found = _MINIMUM_CLAUSE.search(question or "")
    if not found:
        return None
    clause = re.sub(r"[,;\s]*(?:and|then)?[,;\s]*$", "", found.group(0).strip(), flags=re.IGNORECASE)
    rest = (question[: found.start()] + question[found.end():]).strip()
    rest = re.sub(r"\s+", " ", rest)
    rest = re.sub(r"(^|[.?!]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), rest)
    rest = re.sub(r"\s+([.,;?!])", r"\1", rest)
    rest = re.sub(r"[,;]+\s*([.?!])", r"\1", rest)  # "by group,." after the clause is gone
    return (rest, clause) if rest and rest != question else None


_WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                 "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "fifty": 50, "hundred": 100}


def minimum_group_size(question: str) -> int | None:
    """N from "only include groups with at least N patients", or None when the question has no such rule."""
    found = _MINIMUM_CLAUSE.search(question or "")
    if not found:
        return None
    number = re.search(rf"\b({_NUMBER_WORDS})\s+(?:\w+\s+)?(?:patients?|subjects?|cases?|stays?|people)\b", found.group(0), re.IGNORECASE)
    if not number:
        return None
    token = number.group(1).lower()
    return int(token) if token.isdigit() else _WORD_NUMBERS.get(token)


def relaxed_note(clause: str) -> str:
    return (f"The question's rule \"{clause}\" left nothing to show on this data, so the answer below leaves that rule out. "
            "The patient count of each group is shown so you can apply it yourself.")
