"""Splitting a question into its parts when the whole thing could not be answered.

"Calculate A, B and C for each group. Additionally, calculate D for each discharge location." asks for two tables with
different groupings. One SQL query cannot return both, and a small model that tries produces something neither check can
agree on. When the whole question fails, the follow-on request ("Additionally, ...") is asked on its own, with the first
sentence's cohort turned into a restriction inside that request ("Among patients who ..., calculate ..."), so a small
model cannot read it as a separate instruction and answer over everyone. Each part is checked separately. Plain text
surgery on the question: no model is involved.
"""
from __future__ import annotations

import re

_SENTENCE_END = re.compile(r"(?<=[.?!])\s+")
_MARKER = re.compile(
    r"^\s*(?:additionally|in addition|also|further|furthermore|separately|as well)\s*,\s*", re.IGNORECASE
)
_REQUEST_VERB = re.compile(
    r"\b(?:calculate|report|compute|determine|compare|list|show|identify)\b", re.IGNORECASE
)
MIN_FOLLOW_ON_WORDS = 8


def _capitalised(text: str) -> str:
    return text[:1].upper() + text[1:]


def _lowered(text: str) -> str:
    """Lower-case the first letter of a request verb, leaving acronyms (SOFA, ICU) alone."""
    return text[:1].lower() + text[1:] if text[1:2].islower() else text


_IDENTIFY = re.compile(r"^\s*identify\s+(?:all\s+)?patients\s+((?:who|with)\b.*?)\s*[.?!]?\s*$", re.IGNORECASE | re.DOTALL)
_AMONG_IDENTIFY = re.compile(
    r"^\s*(among\b.*?),\s*identify\s+(?:those|(?:all\s+)?patients)\s+((?:who|with)\b.*?)\s*[.?!]?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_AMONG = re.compile(r"^\s*(among\b.*?)\s*,\s*", re.IGNORECASE | re.DOTALL)


def _restriction(first_sentence: str) -> str | None:
    """The first sentence as a restriction phrase to put before the follow-on, or None when it is not a cohort sentence.

    "Identify all patients who X."                    -> "Among patients who X"
    "Among C, identify patients who X."               -> "Among C who X"
    "Among C, calculate ..." (already a restriction)  -> "Among C" """
    match = _IDENTIFY.match(first_sentence)
    if match:
        return f"Among patients {match.group(1)}"
    match = _AMONG_IDENTIFY.match(first_sentence)
    if match:
        return f"{match.group(1)} {match.group(2)}"
    match = _AMONG.match(first_sentence)
    if match and not _REQUEST_VERB.search(match.group(1)):
        return match.group(1)
    return None


def _find_follow_on(question: str):
    """(sentences, index, body) of the first follow-on request, or None."""
    text = (question or "").strip()
    sentences = [s for s in _SENTENCE_END.split(text) if s.strip()]
    for index, sentence in enumerate(sentences):
        if index == 0:
            continue
        marker = _MARKER.match(sentence)
        if not marker:
            continue
        body = sentence[marker.end():].strip()
        if len(body.split()) < MIN_FOLLOW_ON_WORDS or not _REQUEST_VERB.search(body):
            continue
        return sentences, index, body
    return None


def split_parts(question: str) -> list[str]:
    """[main question, follow-on with the first sentence's cohort as a restriction], or [question] when it has no
    separate follow-on.

    A follow-on is a sentence that starts with "Additionally," (or In addition, Also, Further, Furthermore, Separately,
    As well,), asks for something (calculate, report, ...) and has at least eight words once the marker is removed. Only
    the first such sentence is split off; the first sentence of the question is never the follow-on."""
    found = _find_follow_on(question)
    if found is None:
        return [question]
    sentences, index, body = found
    main = " ".join(s.strip() for i, s in enumerate(sentences) if i != index)
    restriction = _restriction(sentences[0])
    if restriction:
        follow_on = f"{restriction}, {_lowered(body)}"
    else:  # not a cohort sentence we recognise: repeat it as it is
        follow_on = f"{sentences[0].strip()} {_capitalised(body)}"
    return [main, follow_on]


_GROUPING = re.compile(
    r"\b(?:for each|to each|in each|by|per|across|within each|broken down by|grouped by)\s+(?:the\s+|their\s+|its\s+)?"
    r"([a-z][a-z _-]{2,40}?)(?=[,.;:]|\s+(?:and|or|where|who|with|that|in|of)\b|$)",
    re.IGNORECASE,
)
_NOISE_WORDS = {"primary", "icu", "their", "the", "its", "a", "an"}


def _normal(text: str) -> str:
    """Lower-case words without plural endings or filler, so 'diagnosis categories' and 'primary diagnosis category'
    compare equal."""
    words = []
    for word in re.sub(r"[^a-z0-9 -]+", " ", (text or "").lower()).split():
        if word in _NOISE_WORDS:
            continue
        if word.endswith("ies") and len(word) > 4:
            word = word[:-3] + "y"
        elif word.endswith("s") and not word.endswith(("ss", "is", "us")) and len(word) > 3:
            word = word[:-1]
        words.append(word)
    return " ".join(words)


def follow_on_has_own_grouping(question: str) -> bool:
    """True when the follow-on request ("Additionally, ...") groups by something the rest of the question never mentions.

    Such a follow-on is a second table with a different grouping, which one SQL query cannot hold, so it is better asked
    separately from the start. A follow-on that only adds measures for the same grouping stays one question."""
    found = _find_follow_on(question)
    if found is None:
        return False
    sentences, index, body = found
    main = _normal(" ".join(s for i, s in enumerate(sentences) if i != index))
    for match in _GROUPING.finditer(body):
        phrase = _normal(match.group(1))
        if phrase and phrase not in main:
            return True
    return False


PARTS_NOTE = ("This question had more than one part, so each part was answered and checked separately. Parts that "
              "could not be verified are listed below.")
