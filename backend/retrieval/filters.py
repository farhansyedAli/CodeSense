"""Retrieval-time filters and duplicate suppression for CodeSense."""

from __future__ import annotations

_TEST_WORDS = ("test", "testing", "pytest", "unittest", "unit test", "test suite")
_DOC_WORDS = ("readme", "documentation", "docs", "tutorial", "guide")


def _is_test_path(path: str) -> bool:
    p = path.lower().replace("\\", "/")
    if p.startswith("tests/") or "/tests/" in "/" + p:
        return True
    if p.startswith("test_") or "/test_" in p:
        return True
    if p.endswith("_test.py"):
        return True
    return False


def _is_doc_path(path: str) -> bool:
    p = path.lower().replace("\\", "/")
    if p.startswith("docs/") or "/docs/" in "/" + p:
        return True
    if p.endswith(".md") or p.endswith(".rst"):
        return True
    return False


def filter_candidates(question: str, chunks: list[dict], candidates: list[int]) -> list[int]:
    q = question.lower()
    wants_tests = any(word in q for word in _TEST_WORDS)
    wants_docs = any(word in q for word in _DOC_WORDS)

    kept: list[int] = []
    for idx in candidates:
        path = chunks[idx]["file_path"]
        if not wants_tests and _is_test_path(path):
            continue
        if not wants_docs and _is_doc_path(path):
            continue
        kept.append(idx)
    return kept if kept else candidates


def dedup_candidates(
    ranked: list[tuple[int, float]],
    chunks: list[dict],
    max_per_key: int = 1,
) -> list[tuple[int, float]]:
    seen: dict[tuple[str, str], int] = {}
    out: list[tuple[int, float]] = []
    for idx, score in ranked:
        chunk = chunks[idx]
        key = (chunk.get("name", ""), chunk.get("chunk_type", ""))
        count = seen.get(key, 0)
        if count >= max_per_key:
            continue
        seen[key] = count + 1
        out.append((idx, score))
    return out
