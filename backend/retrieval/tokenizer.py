"""Code-aware tokenizer for BM25 retrieval."""

from __future__ import annotations

import re

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")
_CAMEL_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")
_KEEP_SHORT = {"id", "db", "os", "ui", "io", "fs", "ok", "py"}


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _IDENT_RE.findall(text):
        low = raw.lower()
        tokens.append(low)
        for part in raw.split("_"):
            if not part:
                continue
            for token in _CAMEL_RE.findall(part):
                if len(token) >= 2 or token.lower() in _KEEP_SHORT:
                    tokens.append(token.lower())
    return [token for token in tokens if len(token) >= 2 or token in _KEEP_SHORT]
