# Retrieval Pipeline Documentation (Rizwan's Work)

Author: Muhammad Rizwan (BSDSF23M013)
Scope: Hybrid retrieval upgrade (Steps 0-4), chunk ID collision fix, BM25 persistence, evaluation harness, and RQ1 ablation benchmarks.

---

## 1. Overview

This document covers the changes made to upgrade CodeSense's retrieval pipeline from plain dense cosine similarity (`dense_only`) to a hybrid sparse-and-dense retrieval pipeline (`hybrid_full`), fix `chunk_id` collisions in the indexer, and add a reproducible evaluation harness.

All retrieval components are implemented in pure Python using dependencies already present in the repository (`numpy`, `scikit-learn`). The `/api/query` response schema (`{question, answer, answer_source, citations, top_results}`) was kept unchanged so the frontend does not need updates.

---

## 2. Files Added and Modified

### Added
- `backend/retrieval/__init__.py` - Marks `retrieval` as a Python package.
- `backend/retrieval/tokenizer.py` - Code-aware tokenizer for BM25 indexing and querying.
- `backend/retrieval/bm25.py` - Pure-Python Okapi BM25 index with JSON serialization.
- `backend/retrieval/filters.py` - Pre-ranking path filtering (tests/docs) and post-ranking deduplication.
- `backend/retrieval/fusion.py` - Weighted Reciprocal Rank Fusion (RRF).
- `backend/retrieval/query_type.py` - Heuristic classifier routing queries to symbol vs natural-language weights.
- `backend/retrieval/pipeline.py` - Central `retrieve()` dispatcher and `DEFAULT_CONFIGS`.
- `backend/evaluation/eval_retrieval.py` - Ablation runner computing Hit@1, Hit@3, Hit@5, and average latency (ms).
- `backend/evaluation/retrieval_bench.json` - 12-query starter benchmark targeting `pallets/flask`.
- `backend/evaluation/results/retrieval_ablation.md` - Step-by-step ablation log.

### Modified
- `backend/indexing/pipeline.py` - Appended `::<start_line>` to `chunk_id` values and added `bm25.json` build/save during `index_repository()`.
- `backend/app/config.py` - Added `retrieval_mode: str = "hybrid_full"` to `Settings`.
- `backend/app/routers/query.py` - Added `_bm25_cache` / `_get_bm25_index()` and wired `POST /api/query` to call `retrieve()`.

---

## 3. Why These Changes Were Made

Inspecting the baseline Flask index (`1,705` chunks) and earlier spike results exposed four problems:

1. **Test-file and doc pollution:** Queries about production code frequently pulled in `tests/test_*.py`, `tests/conftest.py`, or `docs/` files because test names and bodies repeat production keywords.
2. **Duplicate function names:** Names like `index`, `cleanup`, `handler`, `get`, `post`, and `__init__` repeat across files and classes. Without deduplication, top-k results get crowded by repeated definitions.
3. **`chunk_id` collisions:** Using `file_path::name` caused identically named methods inside the same file to collide (the baseline Flask graph collapsed 1,705 chunks down to 1,309 nodes).
4. **Dense-only misses on exact identifiers:** General-purpose embeddings alone struggled on exact symbol queries (e.g., `add_url_rule`, `HTTPBasicAuth`). Pure BM25 alone made test-file pollution worse, so filtering and fusion had to be added together.

---

## 4. Implementation Details (Steps 0-4)

### Step 0: Evaluation Harness
- Created `backend/evaluation/eval_retrieval.py` and `backend/evaluation/retrieval_bench.json` (12 queries across `semantic`, `symbol`, and `test_indicator` categories on `pallets/flask`).
- Fixed `q10` expectation in `retrieval_bench.json` from `app.py` to `scaffold.py`.
- Prints Hit@1, Hit@3, Hit@5, average latency (ms), per-query rank diagnostics, and warnings when a query misses across all modes.

### Step 1: Unique `chunk_id` Fix and BM25 Persistence
- Updated `chunk_repository()` in `backend/indexing/pipeline.py` to format IDs as:
  - `{rel_path}::{name}::{start_line}` for functions/classes
  - `{rel_path}::overview::1` for module overviews
- Result on `flask-reindex-test`: 1,705 unique chunk IDs (no collisions).
- Added `backend/retrieval/tokenizer.py`:
  - Splits `snake_case`, `camelCase`, `PascalCase`, `CONSTANT_CASE`, and dotted attribute paths (`app.route` -> `app`, `route`).
  - Keeps the original lowercased token so exact symbol matches still hit.
  - Preserves short 2-char identifiers (`id`, `db`, `os`, `ui`, `io`, `fs`, `ok`, `py`).
- Added `backend/retrieval/bm25.py`:
  - Okapi BM25 (`k1 = 1.5`, `b = 0.75`).
  - Index text weights chunk name 3x ahead of the first 2,048 characters of code:
    `f"{name} {name} {name}\n{code[:2048]}"`
  - Persists `doc_lengths`, `avgdl`, `df`, and `postings` to `data/indexes/{repo_id}/bm25.json` during `index_repository()`.

### Step 2: Metadata Filtering and Deduplication
- `filter_candidates(question, chunks, candidates)` in `backend/retrieval/filters.py`:
  - Drops test files (`tests/`, `test_*.py`, `*_test.py`) unless the query contains `test`, `testing`, `pytest`, or `unit test`.
  - Drops doc files (`docs/`, `*.md`, `*.rst`) unless the query contains `readme`, `documentation`, `docs`, or `tutorial`.
  - Falls back to the unfiltered candidate list if filtering removes everything.
- `dedup_candidates(ranked, chunks, max_per_key=1)`:
  - Keeps at most one chunk per `(name, chunk_type)` key before slicing to `top_k`.
- Wired `retrieve()` into `backend/app/routers/query.py` with in-memory `_bm25_cache` per `repo_id`.

### Step 3: Sparse BM25 and Weighted RRF
- Added `reciprocal_rank_fusion()` in `backend/retrieval/fusion.py`:
  `score(idx) = sum(w_i / (k + rank_i))` with `k = 60`.
- Merges top-20 dense cosine candidates and top-20 BM25 candidates from the filtered pool without needing raw score calibration across cosine similarity and BM25.

### Step 4: Query-Type Heuristic and Production Default
- Added `classify_query()` and `weights_for_query()` in `backend/retrieval/query_type.py`:
  - Short identifier-shaped queries (no question words, matches `^[A-Za-z_][A-Za-z0-9_.]*$`) -> `"symbol"` -> `(0.3 dense, 0.7 bm25)`.
  - Everything else -> `"natural"` -> `(0.7 dense, 0.3 bm25)`.
- Set `retrieval_mode: str = "hybrid_full"` as the default in `backend/app/config.py`.

### Step 5: Deferred
- Index-time multi-vector LLM summaries were deferred due to API/runtime overhead (~1,705 Groq calls per repository for Flask).

---

## 5. Retrieval Modes (`DEFAULT_CONFIGS` in `backend/retrieval/pipeline.py`)

| Mode | Dense | BM25 | Filter | Dedup | Heuristic | RRF Weights (dense / bm25) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `dense_only` | Yes | No | No | No | No | - |
| `dense_filtered` | Yes | No | Yes | Yes | No | - |
| `bm25_only` | No | Yes | No | No | No | - |
| `hybrid` | Yes | Yes | No | No | No | 0.5 / 0.5 |
| `hybrid_filtered` | Yes | Yes | Yes | Yes | No | 0.5 / 0.5 |
| `hybrid_full` (default) | Yes | Yes | Yes | Yes | Yes | 0.3/0.7 (symbol), 0.7/0.3 (natural) |

---

## 6. Benchmark Results

### 6.1 Final Ablation (`flask-reindex-test`, 12 queries)

| Mode | Hit@1 | Hit@3 | Hit@5 | Change vs `dense_only` |
| :--- | :--- | :--- | :--- | :--- |
| `dense_only` | 0.417 | 0.833 | 0.833 | baseline |
| `dense_filtered` | 0.583 | 0.750 | 0.750 | +0.166 Hit@1, -0.083 Hit@3/Hit@5 |
| `hybrid_filtered` | 0.667 | 0.750 | 0.917 | +0.250 Hit@1, +0.084 Hit@5 |
| `hybrid_full` (default) | 0.667 | 0.750 | 0.917 | +0.250 Hit@1 (+60% relative), +0.084 Hit@5 |

Notes:
- Metadata filtering traded a single-query drop at Hit@3 (0.833 -> 0.750) for stronger Hit@1 and Hit@5 precision.
- `hybrid_full` matched `hybrid_filtered` on this 12-query pilot set because each query represents 8.3% and the benchmark is small. Expanding the query set across more repos is needed to separate dynamic vs static weights.

### 6.2 Earlier Embedding Tests (B1-B4 Reference)

| Model | Dim | Speed (sec/100 chunks) | vs Baseline | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `all-MiniLM-L6-v2` | 384 | 10.23 | 1.00x | Healthy (sim=0.84, unrel=0.24). 8/10 hits. |
| `microsoft/unixcoder-base` | 768 | 159.27 | 15.57x | Healthy (sim=0.81, unrel=0.14). 7/10 hits. Exceeds 3x CPU limit. |
| `microsoft/graphcodebert-base` | 768 | 190.62 | 18.64x | Unrelated cosine=0.84 with mean pooling; 0/10 hits. Dropped. |
| `jinaai/jina-embeddings-v2-base-code` | 768 | - | - | Failed to load due to `transformers` version conflict (< 4.38 required). |

---

## 7. How to Run

### Run the retrieval evaluation harness
From `backend/`:
```bash
python -m evaluation.eval_retrieval --repo flask-reindex-test
```

### Re-index a repository (required if `bm25.json` is missing)
Old indexes created before Step 1 do not contain `bm25.json`. Re-index the repo via the API/UI so `index_repository()` writes the updated `chunk_id` format and `bm25.json`.

### Switch retrieval mode
Change `retrieval_mode` in `backend/app/config.py` (or set `RETRIEVAL_MODE` in `.env`) to any key in `DEFAULT_CONFIGS`.

---

## 8. Troubleshooting and Rollback

| Issue | Likely Cause | Fix |
| :--- | :--- | :--- |
| All benchmark queries miss | Bad ground-truth expectation | Check `data/indexes/<repo>/chunks_full.json` and update `retrieval_bench.json`. |
| `dense_filtered` drops below `dense_only` | Path filter matching valid prod files | Inspect `_is_test_path` logic in `backend/retrieval/filters.py`. |
| `bm25_only` returns empty results | Missing `bm25.json` or empty `df` | Re-index the repository and confirm `bm25.json` exists. |
| `query.py` returns 500 | Missing `retrieval/__init__.py` or import path | Ensure `backend/retrieval/__init__.py` exists and uvicorn runs from `backend/`. |
| Frontend breaks on citations | Non-float score (`numpy.float64`) | Cast scores to Python `float` before returning JSON. |

Rollback:
- Step 4 only: `git revert <commit>` returns `retrieval_mode` to `dense_only`.
- Steps 1-3: `git reset --hard <commit-before-step>`, remove `data/indexes/flask-reindex-test/`, and re-index.

---

## 9. Known Limitations and Next Steps

- `retrieval_bench.json` only has 12 queries on Flask; expand across more repositories and add Hit@10 before tuning weights further.
- Step 5 (index-time LLM summaries / multi-vector retrieval) is not implemented.
- Next priority is supporting RQ2 (structural citation-pairing verification) using the upgraded retrieval output.