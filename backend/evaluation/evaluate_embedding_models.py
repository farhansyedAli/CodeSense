"""
Phase B: retrieval quality on the 20-query ground truth.

Chunks each repo ONCE (function_level, MiniLM tokenizer, budget 256), embeds the
same chunks with every model, and scores top-20 retrieval by cosine similarity.

Usage (from backend/, main venv):
    python -m evaluation.evaluate_embedding_models --models all-MiniLM-L6-v2
    python -m evaluation.evaluate_embedding_models            # all models

Caches live in data/indexes/_eval_cache. Delete it if the chunker changes.
"""
import argparse
import csv
import json
import os
import time
from datetime import date
from pathlib import Path

import numpy as np

from indexing.embedder import REGISTRY, load_embedding_model
from indexing.pipeline import INDEXES_DIR, chunk_repository

HERE = Path(__file__).parent
GT = HERE / "ground_truth.json"
RESULTS = HERE / "results"
CHUNKER = os.environ.get("EVAL_CHUNKER", "function_level")
SUFFIX = "" if CHUNKER == "function_level" else f"_{CHUNKER}"
CACHE = INDEXES_DIR / f"_eval_cache{SUFFIX}"
REPOS_DIR = Path.home() / "Desktop" / "codesense_eval_repos"

CHUNK_MODEL = "all-MiniLM-L6-v2"   # its tokenizer and max length define chunking
TOP_K = 20
TOP_K_SAVE = 10
CSV_FIELDS = ["model", "query_id", "repo", "question", "rank", "file", "start_line",
              "end_line", "chunk_type", "name", "score", "hit", "gold"]


def slug(name):
    return name.replace("/", "__")


def get_chunks(repo):
    f = CACHE / f"chunks_{repo}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    from sentence_transformers import SentenceTransformer
    st = SentenceTransformer(CHUNK_MODEL)
    chunks, _skipped = chunk_repository(
        REPOS_DIR / repo, st.tokenizer, int(st.max_seq_length), chunker_name=CHUNKER
    )
    CACHE.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(chunks), encoding="utf-8")
    return chunks


def embed(model, spec, texts, tag):
    """Encode in length-sorted order (less padding), return in original order."""
    order = np.argsort([len(t) for t in texts], kind="stable")
    ordered = [texts[i] for i in order]
    if spec.loader == "subprocess_venv":      # one call: the worker reloads per call
        vecs = model.encode(ordered)
    else:
        parts, t0 = [], time.time()
        for i in range(0, len(ordered), 256):
            parts.append(model.encode(ordered[i:i + 256]))
            done = min(i + 256, len(ordered))
            print(f"   {tag}: {done}/{len(ordered)}  {time.time() - t0:.0f}s", flush=True)
        vecs = np.concatenate(parts)
    out = np.empty_like(vecs)
    out[order] = vecs
    return out


def is_hit(chunk, gold):
    return any(
        chunk["file_path"] == g["file"]
        and max(chunk["start_line"], g["start_line"]) <= min(chunk["end_line"], g["end_line"])
        for g in gold
    )


def run_model(name, gt, chunks_by_repo):
    spec = REGISTRY[name]
    model = load_embedding_model(name)
    CACHE.mkdir(parents=True, exist_ok=True)

    emb = {}
    for repo, chunks in chunks_by_repo.items():
        f = CACHE / f"emb_{slug(name)}_{repo}.npy"
        if f.exists():
            emb[repo] = np.load(f)
        else:
            emb[repo] = embed(model, spec, [c["embed_text"] for c in chunks], f"{name}/{repo}")
            np.save(f, emb[repo])
        assert emb[repo].shape == (len(chunks), spec.dim), f"shape mismatch for {name}/{repo}"

    qf = CACHE / f"q_{slug(name)}.npy"
    if qf.exists():
        qv = np.load(qf)
    else:
        qv = model.encode_queries([q["question"] for q in gt["queries"]])
        np.save(qf, qv)

    rows, per_query = [], []
    for qi, q in enumerate(gt["queries"]):
        chunks = chunks_by_repo[q["repo"]]
        scores = emb[q["repo"]] @ qv[qi]
        top = np.argsort(-scores)[:TOP_K]
        hits = [is_hit(chunks[j], q["gold"]) for j in top]
        rank = next((r + 1 for r, h in enumerate(hits) if h), None)
        per_query.append({"id": q["id"], "rank": rank, "hits_top5": int(sum(hits[:5]))})
        gold_txt = "; ".join(f"{g['file']}:{g['start_line']}-{g['end_line']}" for g in q["gold"])
        for r, j in enumerate(top[:TOP_K_SAVE], 1):
            c = chunks[j]
            rows.append({
                "model": name, "query_id": q["id"], "repo": q["repo"],
                "question": q["question"], "rank": r, "file": c["file_path"],
                "start_line": c["start_line"], "end_line": c["end_line"],
                "chunk_type": c["chunk_type"], "name": c.get("qualname", c["name"]),
                "score": round(float(scores[j]), 4), "hit": "yes" if hits[r - 1] else "no",
                "gold": gold_txt,
            })

    def recall(k):
        return float(np.mean([1.0 if p["rank"] and p["rank"] <= k else 0.0 for p in per_query]))

    m = {
        "recall@1": recall(1), "recall@5": recall(5), "recall@10": recall(10),
        "precision@5": float(np.mean([p["hits_top5"] / 5 for p in per_query])),
        "mrr": float(np.mean([1 / p["rank"] if p["rank"] else 0.0 for p in per_query])),
    }
    m["weighted"] = 0.5 * m["recall@1"] + 0.3 * m["recall@5"] + 0.2 * m["recall@10"]
    m = {k: round(v, 4) for k, v in m.items()}
    return {"model": name, "dim": spec.dim, "metrics": m, "per_query": per_query}, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=list(REGISTRY))
    args = ap.parse_args()

    gt = json.loads(GT.read_text(encoding="utf-8"))
    chunks_by_repo = {r: get_chunks(r) for r in gt["repos"]}
    print({r: len(c) for r, c in chunks_by_repo.items()}, "chunks")

    RESULTS.mkdir(parents=True, exist_ok=True)
    json_path = RESULTS / f"phase_b_retrieval{SUFFIX}.json"
    csv_path = RESULTS / f"phase_b_details{SUFFIX}.csv"
    old = json.loads(json_path.read_text(encoding="utf-8")) if json_path.exists() else {"models": {}}
    old_rows = []
    if csv_path.exists():
        with open(csv_path, newline="", encoding="utf-8") as f:
            old_rows = list(csv.DictReader(f))

    for name in args.models:
        print(f"\n=== {name}")
        res, rows = run_model(name, gt, chunks_by_repo)
        old["models"][name] = res
        old_rows = [r for r in old_rows if r["model"] != name] + rows
        m = res["metrics"]
        print(f"   R@1={m['recall@1']} R@5={m['recall@5']} R@10={m['recall@10']} "
              f"P@5={m['precision@5']} MRR={m['mrr']} weighted={m['weighted']}")

    old["config"] = {
        "date": str(date.today()), "chunker": CHUNKER, "chunk_tokenizer_model": CHUNK_MODEL,
        "token_budget": 256, "embedded_text": "embed_text (header + code)",
        "top_k": TOP_K, "repos": gt["repos"],
        "chunk_counts": {r: len(c) for r, c in chunks_by_repo.items()},
        "recall_definition": "hit rate: any chunk in top-k overlaps a gold range",
        "weighted_score": "0.5*R@1 + 0.3*R@5 + 0.2*R@10",
    }
    json_path.write_text(json.dumps(old, indent=2), encoding="utf-8")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        w.writerows(old_rows)
    print(f"\nWrote {json_path.name} and {csv_path.name}")


if __name__ == "__main__":
    main()