"""The independent checker: re-answers a question on its own so the two answers can be compared.

Public surface: `check_question` runs the checker's own generate/review loop over the dictionary and returns a
`CheckerResult` (see agent.py). Models only ever see the data dictionary, never data rows.
"""

from .agent import CheckerResult, check_question

__all__ = ["CheckerResult", "check_question"]
