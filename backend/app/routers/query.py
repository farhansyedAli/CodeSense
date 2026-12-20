import json
import logging
import time
import uuid
from pathlib import Path

import networkx as nx
import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from indexing.embedder import REGISTRY, load_embedding_model

from app.config import settings
from app.database import get_db
from app.services import llm_service
from app.services import repository_service as svc
from retrieval.graph_expand import expand_with_graph
from retrieval.pipeline import retrieve

router = APIRouter(tags=["query"])
logger = logging.getLogger(__name__)

INDEXES_DIR = Path(__file__).resolve().parent.parent.parent.parent / "data" / "indexes"
_model_cache: dict = {}
_bm25_cache: dict[str, object] = {}
_graph_cache: dict[str, nx.DiGraph] = {}


def _get_bm25_index(repo_id: str):
    if repo_id in _bm25_cache:
        logger.debug("BM25 index cache hit", extra={"repo_id": repo_id, "stage": "bm25_load"})
        return _bm25_cache[repo_id]
    path = INDEXES_DIR / repo_id / "bm25.json"
    if not path.exists():
        logger.info(
            "BM25 index file is missing path=%s",
            path,
            extra={"repo_id": repo_id, "stage": "bm25_load"},
        )
        return None
    from retrieval.bm25 import BM25Index
    logger.info("Loading BM25 index path=%s", path, extra={"repo_id": repo_id, "stage": "bm25_load"})
    started = time.perf_counter()
    try:
        index = BM25Index.load(str(path))
    except Exception:
        logger.exception("Could not load BM25 index", extra={"repo_id": repo_id, "stage": "bm25_load"})
        raise
    _bm25_cache[repo_id] = index
    logger.info(
        "BM25 index loaded documents=%s terms=%s duration_seconds=%.3f",
        index.N,
        len(index.df),
        time.perf_counter() - started,
        extra={"repo_id": repo_id, "stage": "bm25_load"},
    )
    return index


def _get_graph(repo_id: str) -> nx.DiGraph | None:
    if repo_id in _graph_cache:
        logger.debug("Dependency graph cache hit", extra={"repo_id": repo_id, "stage": "graph_load"})
        return _graph_cache[repo_id]
    path = INDEXES_DIR / repo_id / "graph.graphml"
    if not path.exists():
        logger.warning(
            "Dependency graph file is missing path=%s",
            path,
            extra={"repo_id": repo_id, "stage": "graph_load"},
        )
        return None
    logger.info("Loading dependency graph path=%s", path, extra={"repo_id": repo_id, "stage": "graph_load"})
    try:
        g = nx.read_graphml(path)
    except Exception:
        logger.exception("Could not load dependency graph", extra={"repo_id": repo_id, "stage": "graph_load"})
        raise
    _graph_cache[repo_id] = g
    logger.info(
        "Dependency graph loaded nodes=%s edges=%s",
        g.number_of_nodes(),
        g.number_of_edges(),
        extra={"repo_id": repo_id, "stage": "graph_load"},
    )
    return g


def _load_index(repo_id: str):
    index_dir = INDEXES_DIR / repo_id
    logger.info("Loading repository index path=%s", index_dir, extra={"repo_id": repo_id, "stage": "index_load"})
    if not index_dir.exists():
        logger.error("Repository index directory is missing", extra={"repo_id": repo_id, "stage": "index_load"})
        raise HTTPException(
            status_code=404,
            detail="Repository has not been indexed yet.",
        )

    with open(index_dir / "chunks_full.json") as f:
        chunks = json.load(f)
    with open(index_dir / "metadata.json") as f:
        metadata = json.load(f)

    embeddings = np.load(index_dir / "embeddings.npz")["embeddings"]
    model_name = metadata["embedding_model"]

    # Integrity checks: a damaged or mismatched index must fail loudly.
    expected_dim = metadata.get("embedding_dim")   # absent in older indexes
    if expected_dim is not None and embeddings.shape[1] != expected_dim:
        logger.error(
            "Index embedding dimension mismatch actual=%s expected=%s",
            embeddings.shape[1],
            expected_dim,
            extra={"repo_id": repo_id, "stage": "index_validate"},
        )
        raise HTTPException(
            status_code=500,
            detail=f"Index is inconsistent: embeddings have {embeddings.shape[1]} dimensions, "
                   f"metadata says {expected_dim}. Re-index the repository.",
        )
    if embeddings.shape[0] != len(chunks):
        logger.error(
            "Index chunk and embedding counts differ chunks=%s embeddings=%s",
            len(chunks),
            embeddings.shape[0],
            extra={"repo_id": repo_id, "stage": "index_validate"},
        )
        raise HTTPException(
            status_code=500,
            detail="Index is inconsistent: embedding count does not match chunk count. "
                   "Re-index the repository.",
        )

    # Query with the SAME model that built this index.
    if model_name not in REGISTRY:
        logger.error(
            "Index references unknown embedding model model=%s",
            model_name,
            extra={"repo_id": repo_id, "stage": "model_load"},
        )
        raise HTTPException(
            status_code=500,
            detail=f"Index was built with unknown model {model_name!r}. Re-index the repository.",
        )
    if REGISTRY[model_name].loader == "subprocess_venv":
        logger.error(
            "Index embedding model is unsupported for serving model=%s",
            model_name,
            extra={"repo_id": repo_id, "stage": "model_load"},
        )
        raise HTTPException(
            status_code=501,
            detail=f"{model_name} cannot serve queries (it needs a persistent worker). "
                   "Re-index with another model.",
        )
    if model_name not in _model_cache:
        logger.info(
            "Loading query embedding model model=%s",
            model_name,
            extra={"repo_id": repo_id, "stage": "model_load"},
        )
        try:
            _model_cache[model_name] = load_embedding_model(model_name)
        except Exception:
            logger.exception(
                "Could not load query embedding model",
                extra={"repo_id": repo_id, "stage": "model_load"},
            )
            raise
    model = _model_cache[model_name]

    logger.info(
        "Repository index loaded chunks=%s embedding_shape=%s model=%s",
        len(chunks),
        embeddings.shape,
        model_name,
        extra={"repo_id": repo_id, "stage": "index_load"},
    )
    return chunks, embeddings, model, metadata


@router.post("/query")
async def query(
    payload: dict,
    db: AsyncSession = Depends(get_db),
):
    repo_id = payload.get("repo_id")
    question = payload.get("question", "").strip()

    if not repo_id or not question:
        logger.warning(
            "Query rejected because repo_id or question is missing",
            extra={"stage": "request_validate"},
        )
        raise HTTPException(
            status_code=400,
            detail="Both repo_id and question are required.",
        )

    query_id = uuid.uuid4().hex[:12]
    context = {
        "repo_id": repo_id,
        "query_id": query_id,
        "retrieval_mode": settings.retrieval_mode,
    }
    logger.info(
        "Query started mode=%s top_k=%s question_length=%s",
        settings.retrieval_mode,
        settings.llm_top_k,
        len(question),
        extra={**context, "stage": "request"},
    )
    stage = "repository_lookup"
    try:
        repo = await svc.get_repository(db, repo_id)
        if not repo or repo.status != "ready":
            logger.warning(
                "Query rejected because repository is not ready",
                extra={**context, "stage": stage},
            )
            raise HTTPException(
                status_code=409,
                detail="Repository is not ready to be queried.",
            )

        stage = "index_load"
        chunks, embeddings, model, metadata = _load_index(repo_id)

        stage = "bm25_load"
        bm25_index = _get_bm25_index(repo_id)
        logger.info(
            "Retrieval inputs ready bm25_available=%s embedding_model=%s",
            bm25_index is not None,
            metadata["embedding_model"],
            extra={**context, "stage": stage},
        )
        stage = "retrieve"
        ranked = retrieve(
            question=question,
            chunks=chunks,
            embeddings=embeddings,
            model=model,
            bm25_index=bm25_index,
            mode=settings.retrieval_mode,
            top_k=settings.llm_top_k,
            repo_id=repo_id,
            query_id=query_id,
        )
        top_indices = [idx for idx, _score in ranked]
        score_by_idx = {idx: float(score) for idx, score in ranked}

        stage = "graph_expand"
        graph = _get_graph(repo_id)
        expanded_indices, graph_ctx = expand_with_graph(
            ranked,
            chunks,
            graph,
            repo_id=repo_id,
            query_id=query_id,
        )
        graph_used = graph is not None and bool(graph_ctx)
        logger.info(
            "Graph expansion completed seeds=%s expanded=%s graph_used=%s",
            len(ranked),
            len(expanded_indices),
            graph_used,
            extra={**context, "stage": stage},
        )

        results = []
        for idx in top_indices:
            chunk = chunks[idx]
            results.append({
                "score": score_by_idx[idx],
                "file": chunk["file_path"],
                "start_line": chunk["start_line"],
                "end_line": chunk["end_line"],
                "name": chunk["name"],
                "chunk_type": chunk["chunk_type"],
                "code_preview": chunk["code"][:400],
            })

        llm_chunks = []
        for idx in expanded_indices:
            chunk = chunks[idx]
            entry = {
                "file": chunk["file_path"],
                "start_line": chunk["start_line"],
                "end_line": chunk["end_line"],
                "name": chunk["name"],
                "chunk_type": chunk["chunk_type"],
                "code": chunk["code"],
            }
            if idx in graph_ctx:
                entry["graph"] = graph_ctx[idx]
            llm_chunks.append(entry)

        stage = "answer_generation"
        logger.info(
            "Generating answer context_chunks=%s graph_used=%s",
            len(llm_chunks),
            graph_used,
            extra={**context, "stage": stage},
        )
        answer = await llm_service.generate_answer(question, llm_chunks)
        answer_source = "llm"
        if answer is None:
            answer_source = "fallback"
            if not results:
                logger.error(
                    "No retrieval results available for fallback response",
                    extra={**context, "stage": stage},
                )
                raise HTTPException(
                    status_code=500,
                    detail="No results were retrieved for this query.",
                )
            top = results[0]
            answer = (
                f"The most relevant code is in {top['file']} "
                f"(lines {top['start_line']}-{top['end_line']}), "
                f"in the {top['chunk_type']} `{top['name']}`."
            )

        logger.info(
            "Query completed answer_source=%s citations=%s context_chunks=%s graph_used=%s",
            answer_source,
            len(results),
            len(llm_chunks),
            graph_used,
            extra={**context, "stage": "complete"},
        )
        return {
            "question": question,
            "answer": answer,
            "answer_source": answer_source,
            "graph_used": graph_used,
            "citations": [
                {
                    "file": r["file"],
                    "start_line": r["start_line"],
                    "end_line": r["end_line"],
                    "name": r["name"],
                    "score": r["score"],
                }
                for r in results
            ],
            "top_results": results,
        }
    except HTTPException as exc:
        logger.warning(
            "Query ended with HTTP error status=%s detail=%s",
            exc.status_code,
            exc.detail,
            extra={**context, "stage": stage},
        )
        raise
    except Exception:
        logger.exception("Query pipeline failed", extra={**context, "stage": stage})
        raise
