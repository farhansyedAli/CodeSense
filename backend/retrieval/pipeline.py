"""Retrieval pipeline for CodeSense."""

from __future__ import annotations

import numpy as np
from sklearn.metrics.pairwise import cosine_similarity

from retrieval.filters import dedup_candidates, filter_candidates
from retrieval.fusion import reciprocal_rank_fusion
from retrieval.query_type import weights_for_query


DEFAULT_CONFIGS: dict[str, dict] = {
    "dense_only": {"use_dense": True, "use_bm25": False, "filter": False, "dedup": False, "heuristic": False},
    "dense_filtered": {"use_dense": True, "use_bm25": False, "filter": True, "dedup": True, "heuristic": False},
    "bm25_only": {"use_dense": False, "use_bm25": True, "filter": False, "dedup": False, "heuristic": False},
    "hybrid": {"use_dense": True, "use_bm25": True, "filter": False, "dedup": False, "heuristic": False, "dense_weight": 0.5, "bm25_weight": 0.5, "rrf_k": 60},
    "hybrid_filtered": {"use_dense": True, "use_bm25": True, "filter": True, "dedup": True, "heuristic": False, "dense_weight": 0.5, "bm25_weight": 0.5, "rrf_k": 60},
    "hybrid_full": {"use_dense": True, "use_bm25": True, "filter": True, "dedup": True, "heuristic": True, "dense_weight": 0.5, "bm25_weight": 0.5, "rrf_k": 60},
}


def _dense_rank(question: str, candidates: list[int], embeddings: np.ndarray, model, top_k: int) -> list[tuple[int, float]]:
    encoder = getattr(model, "encode_queries", None) or model.encode
    qvec = encoder([question])
    sims = cosine_similarity(qvec, embeddings)[0]
    ranked = sorted(((idx, float(sims[idx])) for idx in candidates), key=lambda item: item[1], reverse=True)
    return ranked[:top_k]


def _bm25_rank(question: str, candidates: list[int], bm25_index, top_k: int) -> list[tuple[int, float]]:
    if bm25_index is None:
        return []
    all_ranked = bm25_index.query(question, top_k=len(candidates))
    candidate_set = set(candidates)
    return [(idx, score) for idx, score in all_ranked if idx in candidate_set][:top_k]


def retrieve(
    question: str,
    chunks: list[dict],
    embeddings: np.ndarray,
    model,
    bm25_index,
    mode: str = "dense_only",
    top_k: int = 5,
) -> list[tuple[int, float]]:
    cfg = DEFAULT_CONFIGS.get(mode)
    if cfg is None:
        raise ValueError(f"Unknown retrieval mode: {mode}")

    candidates = list(range(len(chunks)))
    if cfg.get("filter"):
        candidates = filter_candidates(question, chunks, candidates)

    dense_ranked: list[tuple[int, float]] = []
    if cfg.get("use_dense"):
        dense_ranked = _dense_rank(question, candidates, embeddings, model, top_k=20)

    bm25_ranked: list[tuple[int, float]] = []
    if cfg.get("use_bm25"):
        bm25_ranked = _bm25_rank(question, candidates, bm25_index, top_k=20)

    if cfg.get("use_dense") and cfg.get("use_bm25") and bm25_ranked:
        if cfg.get("heuristic"):
            dense_weight, bm25_weight = weights_for_query(question)
        else:
            dense_weight = cfg["dense_weight"]
            bm25_weight = cfg["bm25_weight"]
        fused = reciprocal_rank_fusion(
            [dense_ranked, bm25_ranked],
            weights=[dense_weight, bm25_weight],
            k=cfg.get("rrf_k", 60),
        )
    elif cfg.get("use_dense"):
        fused = dense_ranked
    elif cfg.get("use_bm25"):
        fused = bm25_ranked
    else:
        return []

    if cfg.get("dedup"):
        fused = dedup_candidates(fused, chunks, max_per_key=1)

    return fused[:top_k]
