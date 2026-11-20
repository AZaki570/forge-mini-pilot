"""Word matching shared by the context builder and the example library."""
import re

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "by", "for", "from", "how",
    "in", "is", "it", "many", "of", "on", "or", "the", "to", "was",
    "were", "what", "which", "with", "patient", "patients", "cohort",
    "dataset", "average", "avg", "mean", "count", "number", "total",
    "highest", "lowest", "maximum", "minimum", "compare", "comparison",
    "distribution", "plot", "chart", "graph", "trend", "show", "values",
    "value", "rate", "percent", "percentage", "by", "per",
}


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.casefold())
        if len(token) > 2 and token not in STOP_WORDS
    }
