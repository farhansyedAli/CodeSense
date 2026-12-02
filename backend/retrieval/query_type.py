"""Query-type classification and per-query fusion weights."""

from __future__ import annotations

import re

_QUESTION_WORDS = (
    "how", "what", "where", "why", "which", "when", "who",
    "does", "is", "are", "explain", "describe", "show me", "tell me",
)
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")


def classify_query(question: str) -> str:
    q = question.strip()
    if not q:
        return "natural"

    words = q.split()
    q_low = q.lower()
    if any(word in q_low for word in _QUESTION_WORDS):
        return "natural"
    if len(words) == 1 and _IDENT_RE.match(q) and len(q) <= 40:
        return "symbol"
    if len(words) <= 3 and _IDENT_RE.match(q.replace(" ", "")):
        return "symbol"
    return "natural"


def weights_for_query(question: str) -> tuple[float, float]:
    if classify_query(question) == "symbol":
        return 0.6, 0.4
    return 0.5, 0.5
