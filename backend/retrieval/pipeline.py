"""Retrieval pipeline for CodeSense."""

from __future__ import annotations

import logging
import time

import numpy as np
from sklearn.metrics.pairwise import cosine_similarity

from retrieval.filters import dedup_candidates, filter_candidates
from retrieval.fusion import reciprocal_rank_fusion
from retrieval.query_type import classify_query, weights_for_query

logger = logging.getLogger(__name__)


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
    repo_id: str | None = None,
    query_id: str | None = None,
) -> list[tuple[int, float]]:
    context = {
        "repo_id": repo_id or "-",
        "query_id": query_id or "-",
        "retrieval_mode": mode,
    }
    started = time.perf_counter()
    stage = "configuration"
    logger.info(
        "Retrieval started chunks=%s top_k=%s bm25_available=%s",
        len(chunks),
        top_k,
        bm25_index is not None,
        extra={**context, "stage": stage},
    )

    try:
        cfg = DEFAULT_CONFIGS.get(mode)
        if cfg is None:
            raise ValueError(f"Unknown retrieval mode: {mode}")
        logger.info(
            "Retrieval mode configuration use_dense=%s use_bm25=%s filter=%s "
            "dedup=%s heuristic=%s",
            cfg.get("use_dense"),
            cfg.get("use_bm25"),
            cfg.get("filter"),
            cfg.get("dedup"),
            cfg.get("heuristic"),
            extra={**context, "stage": stage},
        )

        candidates = list(range(len(chunks)))
        if cfg.get("filter"):
            stage = "filter"
            candidates = filter_candidates(question, chunks, candidates)
            logger.info(
                "Candidate filtering completed remaining=%s",
                len(candidates),
                extra={**context, "stage": stage},
            )
        else:
            logger.info(
                "Candidate filtering disabled candidates=%s",
                len(candidates),
                extra={**context, "stage": "filter"},
            )

        dense_ranked: list[tuple[int, float]] = []
        if cfg.get("use_dense"):
            stage = "dense_rank"
            dense_started = time.perf_counter()
            dense_ranked = _dense_rank(question, candidates, embeddings, model, top_k=20)
            logger.info(
                "Dense ranking completed results=%s duration_seconds=%.3f",
                len(dense_ranked),
                time.perf_counter() - dense_started,
                extra={**context, "stage": stage},
            )

        bm25_ranked: list[tuple[int, float]] = []
        if cfg.get("use_bm25"):
            stage = "bm25_rank"
            if bm25_index is None:
                logger.warning(
                    "BM25 mode requested but no BM25 index is available",
                    extra={**context, "stage": stage},
                )
            else:
                bm25_started = time.perf_counter()
                bm25_ranked = _bm25_rank(question, candidates, bm25_index, top_k=20)
                logger.info(
                    "BM25 ranking completed results=%s duration_seconds=%.3f",
                    len(bm25_ranked),
                    time.perf_counter() - bm25_started,
                    extra={**context, "stage": stage},
                )

        if cfg.get("use_dense") and cfg.get("use_bm25") and bm25_ranked:
            stage = "fusion"
            if cfg.get("heuristic"):
                dense_weight, bm25_weight = weights_for_query(question)
            else:
                dense_weight = cfg["dense_weight"]
                bm25_weight = cfg["bm25_weight"]
            logger.info(
                "Fusing rankings query_type=%s dense_weight=%.2f bm25_weight=%.2f rrf_k=%s",
                classify_query(question),
                dense_weight,
                bm25_weight,
                cfg.get("rrf_k", 60),
                extra={**context, "stage": stage},
            )
            fused = reciprocal_rank_fusion(
                [dense_ranked, bm25_ranked],
                weights=[dense_weight, bm25_weight],
                k=cfg.get("rrf_k", 60),
            )
        elif cfg.get("use_dense"):
            stage = "fusion"
            if cfg.get("use_bm25"):
                logger.warning(
                    "Hybrid retrieval has no BM25 results; returning dense ranking",
                    extra={**context, "stage": stage},
                )
            fused = dense_ranked
        elif cfg.get("use_bm25"):
            stage = "fusion"
            fused = bm25_ranked
        else:
            stage = "fusion"
            return []

        if cfg.get("dedup"):
            stage = "dedup"
            before_dedup = len(fused)
            fused = dedup_candidates(fused, chunks, max_per_key=1)
            logger.info(
                "Candidate deduplication completed before=%s after=%s",
                before_dedup,
                len(fused),
                extra={**context, "stage": stage},
            )

        ranked = fused[:top_k]
        top_locations = [
            {
                "file": chunks[idx].get("file_path"),
                "start_line": chunks[idx].get("start_line"),
                "end_line": chunks[idx].get("end_line"),
                "score": round(float(score), 6),
            }
            for idx, score in ranked[:5]
        ]
        logger.info(
            "Retrieval completed results=%s duration_seconds=%.3f top_results=%s",
            len(ranked),
            time.perf_counter() - started,
            top_locations,
            extra={**context, "stage": "complete"},
        )
        return ranked
    except Exception:
        logger.exception("Retrieval pipeline failed", extra={**context, "stage": stage})
        raise
