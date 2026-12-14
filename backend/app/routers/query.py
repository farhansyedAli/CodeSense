import json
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

INDEXES_DIR = Path(__file__).resolve().parent.parent.parent.parent / "data" / "indexes"
_model_cache: dict = {}
_bm25_cache: dict[str, object] = {}
_graph_cache: dict[str, nx.DiGraph] = {}


def _get_bm25_index(repo_id: str):
    if repo_id in _bm25_cache:
        return _bm25_cache[repo_id]
    path = INDEXES_DIR / repo_id / "bm25.json"
    if not path.exists():
        return None
    from retrieval.bm25 import BM25Index
    index = BM25Index.load(str(path))
    _bm25_cache[repo_id] = index
    return index


def _get_graph(repo_id: str) -> nx.DiGraph | None:
    if repo_id in _graph_cache:
        return _graph_cache[repo_id]
    path = INDEXES_DIR / repo_id / "graph.graphml"
    if not path.exists():
        return None
    g = nx.read_graphml(path)
    _graph_cache[repo_id] = g
    return g


def _load_index(repo_id: str):
    index_dir = INDEXES_DIR / repo_id
    if not index_dir.exists():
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
        raise HTTPException(
            status_code=500,
            detail=f"Index is inconsistent: embeddings have {embeddings.shape[1]} dimensions, "
                   f"metadata says {expected_dim}. Re-index the repository.",
        )
    if embeddings.shape[0] != len(chunks):
        raise HTTPException(
            status_code=500,
            detail="Index is inconsistent: embedding count does not match chunk count. "
                   "Re-index the repository.",
        )

    # Query with the SAME model that built this index.
    if model_name not in REGISTRY:
        raise HTTPException(
            status_code=500,
            detail=f"Index was built with unknown model {model_name!r}. Re-index the repository.",
        )
    if REGISTRY[model_name].loader == "subprocess_venv":
        raise HTTPException(
            status_code=501,
            detail=f"{model_name} cannot serve queries (it needs a persistent worker). "
                   "Re-index with another model.",
        )
    if model_name not in _model_cache:
        _model_cache[model_name] = load_embedding_model(model_name)
    model = _model_cache[model_name]

    return chunks, embeddings, model, metadata


@router.post("/query")
async def query(
    payload: dict,
    db: AsyncSession = Depends(get_db),
):
    repo_id = payload.get("repo_id")
    question = payload.get("question", "").strip()

    if not repo_id or not question:
        raise HTTPException(
            status_code=400,
            detail="Both repo_id and question are required.",
        )

    repo = await svc.get_repository(db, repo_id)
    if not repo or repo.status != "ready":
        raise HTTPException(
            status_code=409,
            detail="Repository is not ready to be queried.",
        )

    chunks, embeddings, model, _metadata = _load_index(repo_id)

    bm25_index = _get_bm25_index(repo_id)
    ranked = retrieve(
        question=question,
        chunks=chunks,
        embeddings=embeddings,
        model=model,
        bm25_index=bm25_index,
        mode=settings.retrieval_mode,
        top_k=settings.llm_top_k,
    )
    top_indices = [idx for idx, _score in ranked]
    score_by_idx = {idx: float(score) for idx, score in ranked}

    # Graph expansion: pull 1-hop callers/callees of the top chunks so the LLM
    # gets call-site context. Citations stay as the originally ranked top-k.
    graph = _get_graph(repo_id)
    expanded_indices, graph_ctx = expand_with_graph(ranked, chunks, graph)
    graph_used = graph is not None and bool(graph_ctx)

    # Build the response payload (previews) from the ranked top-k, and the
    # LLM input (full code) from the expanded set so the LLM sees neighbors.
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

    # Ask the LLM to answer from the retrieved chunks. generate_answer returns
    # None when the key is missing or the Groq call fails, in which case we
    # fall back to the deterministic template answer.
    answer = await llm_service.generate_answer(question, llm_chunks)
    answer_source = "llm"
    if answer is None:
        answer_source = "fallback"
        top = results[0]
        answer = (
            f"The most relevant code is in {top['file']} "
            f"(lines {top['start_line']}-{top['end_line']}), "
            f"in the {top['chunk_type']} `{top['name']}`."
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
