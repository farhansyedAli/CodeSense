"""Reciprocal Rank Fusion for CodeSense retrieval."""

from __future__ import annotations


def reciprocal_rank_fusion(
    rankings: list[list[tuple[int, float]]],
    weights: list[float] | None = None,
    k: int = 60,
    top_k: int | None = None,
) -> list[tuple[int, float]]:
    if weights is None:
        weights = [1.0] * len(rankings)
    if len(weights) != len(rankings):
        raise ValueError("weights and rankings must have equal length")

    scores: dict[int, float] = {}
    for ranked, weight in zip(rankings, weights):
        for rank, (idx, _score) in enumerate(ranked, start=1):
            scores[idx] = scores.get(idx, 0.0) + weight / (k + rank)

    fused = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    return fused[:top_k] if top_k is not None else fused
