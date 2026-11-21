"""Ablation runner for CodeSense retrieval."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from statistics import mean

import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
from sentence_transformers import SentenceTransformer

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in __import__("sys").path:
    __import__("sys").path.insert(0, str(_BACKEND))

INDEXES_DIR = _BACKEND.parent / "data" / "indexes"


def find_repo_id(prefer: str | None, url_hint: str) -> str:
    candidates = []
    for d in INDEXES_DIR.iterdir():
        if not d.is_dir():
            continue
        meta_path = d / "metadata.json"
        if not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text())
        if prefer and d.name == prefer:
            return d.name
        if url_hint.lower() in meta.get("repo_url", "").lower():
            candidates.append(d.name)
    if not candidates:
        available = [d.name for d in INDEXES_DIR.iterdir() if d.is_dir()]
        raise SystemExit(
            f"No index found matching '{url_hint}' or id='{prefer}'. "
            f"Available: {available}"
        )
    return candidates[0]


def load_bench() -> dict:
    path = Path(__file__).resolve().parent / "retrieval_bench.json"
    return json.loads(path.read_text())


def load_index(repo_id: str):
    d = INDEXES_DIR / repo_id
    chunks = json.loads((d / "chunks_full.json").read_text())
    meta = json.loads((d / "metadata.json").read_text())
    embeddings = np.load(d / "embeddings.npz")["embeddings"]
    model = SentenceTransformer(meta["embedding_model"])
    return chunks, embeddings, model, meta


def dense_only(question, chunks, embeddings, model, top_k=20):
    qvec = model.encode([question], show_progress_bar=False)
    sims = cosine_similarity(qvec, embeddings)[0]
    ranked = sorted(enumerate(sims), key=lambda x: x[1], reverse=True)
    return [(int(i), float(s)) for i, s in ranked[:top_k]]


def _try_import_retrieval():
    try:
        from retrieval import pipeline
        return pipeline
    except ImportError:
        return None


def matches(chunk: dict, expected: dict) -> bool:
    if "file_contains" in expected:
        if expected["file_contains"].lower() not in chunk["file_path"].lower():
            return False
    if "name" in expected:
        if chunk.get("name") != expected["name"]:
            return False
    if "chunk_type" in expected:
        if chunk.get("chunk_type") != expected["chunk_type"]:
            return False
    return True


def rank_of_match(ranked, chunks: list[dict], expected: dict) -> int:
    for rank, (idx, _) in enumerate(ranked, start=1):
        if matches(chunks[idx], expected):
            return rank
    return -1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-id", default=None)
    ap.add_argument("--mode", default=None)
    ap.add_argument("--top-k", type=int, default=20)
    args = ap.parse_args()

    bench = load_bench()
    repo_id = find_repo_id(args.repo_id, bench["repo_url_contains"])
    chunks, embeddings, model, meta = load_index(repo_id)

    print(f"Repo:       {meta['repo_url']}")
    print(f"Repo ID:    {repo_id}")
    print(f"Chunks:     {len(chunks)}")
    print(f"Embeddings: {embeddings.shape}")
    print(f"Queries:    {len(bench['queries'])}")
    print()

    modes = {"dense_only": lambda q: dense_only(q, chunks, embeddings, model, args.top_k)}
    retrieval = _try_import_retrieval()
    bm25_index = None

    if retrieval is not None:
        bm25_path = INDEXES_DIR / repo_id / "bm25.json"
        try:
            from retrieval.bm25 import BM25Index
            if bm25_path.exists():
                bm25_index = BM25Index.load(str(bm25_path))
                print(f"BM25 loaded from {bm25_path}")
            else:
                print("BM25 not persisted; building from chunks...")
                bm25_index = BM25Index.build(chunks)
        except Exception as exc:
            print(f"BM25 unavailable: {exc}")

        for mode_name in retrieval.DEFAULT_CONFIGS:
            def _make(mode=mode_name):
                def _run(q):
                    return retrieval.retrieve(
                        question=q,
                        chunks=chunks,
                        embeddings=embeddings,
                        model=model,
                        bm25_index=bm25_index,
                        mode=mode,
                        top_k=args.top_k,
                    )
                return _run
            modes[mode_name] = _make()

    if args.mode:
        modes = {k: v for k, v in modes.items() if k == args.mode}
        if not modes:
            raise SystemExit(f"Unknown mode: {args.mode}")

    results = {mode: [] for mode in modes}
    latencies = {mode: [] for mode in modes}
    per_query = {mode: {} for mode in modes}

    for query in bench["queries"]:
        for mode_name, fn in modes.items():
            t0 = time.perf_counter()
            ranked = fn(query["question"])
            dt = (time.perf_counter() - t0) * 1000
            latencies[mode_name].append(dt)
            rank = rank_of_match(ranked, chunks, query["expected"])
            results[mode_name].append(rank)
            per_query[mode_name][query["id"]] = rank

    n = len(bench["queries"])
    header = f"{'Mode':<22} {'Hit@1':>7} {'Hit@3':>7} {'Hit@5':>7} {'AvgMs':>8}"
    print(header)
    print("-" * len(header))
    for mode_name in modes:
        ranks = results[mode_name]
        h1 = sum(1 for r in ranks if r == 1) / n
        h3 = sum(1 for r in ranks if 1 <= r <= 3) / n
        h5 = sum(1 for r in ranks if 1 <= r <= 5) / n
        avg_ms = mean(latencies[mode_name])
        print(f"{mode_name:<22} {h1:>7.3f} {h3:>7.3f} {h5:>7.3f} {avg_ms:>8.1f}")

    print()
    print("Per-query ranks ('-' = miss):")
    print(f"{'Query':<8} " + " ".join(f"{m[:14]:>15}" for m in modes))
    for q in bench["queries"]:
        row = " ".join(
            f"{(str(per_query[m][q['id']]) if per_query[m][q['id']] > 0 else '-'):>15}"
            for m in modes
        )
        print(f"{q['id']:<8} {row}")

    suspicious = [
        q["id"] for q in bench["queries"]
        if all(per_query[m][q["id"]] == -1 for m in modes)
    ]
    if suspicious:
        print()
        print(f"[!] Queries that missed in ALL modes — verify expected chunk: {suspicious}")


if __name__ == "__main__":
    main()
