# Retrieval Ablation - Flask

## Step 0 (existing Flask index baseline)
| Mode | Hit@1 | Hit@3 | Hit@5 | AvgMs |
|---|---:|---:|---:|---:|
| dense_only | 0.500 | 0.833 | 0.833 | 37.6 |

The q10 expectation was corrected from `app.py` to `scaffold.py`; all 12 benchmark queries then hit at least once in the dense top-20.

## Step 1 (dedicated re-index)
The `flask-reindex-test` index contains 1705 chunks, 1705 unique chunk IDs, and a persisted BM25 index with 4333 terms.

| Mode | Hit@1 | Hit@3 | Hit@5 | AvgMs |
|---|---:|---:|---:|---:|
| dense_only | 0.417 | 0.833 | 0.833 | 372.4 |

The dedicated clone has slightly different content than the earlier Flask index, so Step 2 onward use this index as the reproducible baseline.

## Step 2 (metadata filter + dedup)
| Mode | Hit@1 | Hit@3 | Hit@5 | AvgMs |
|---|---:|---:|---:|---:|
| dense_only | 0.417 | 0.833 | 0.833 | 41.6 |
| dense_filtered | 0.583 | 0.750 | 0.750 | 57.5 |

Delta versus dense_only: Hit@1 +0.166, Hit@3 -0.083, Hit@5 -0.083.

## Step 3 (BM25 + RRF)
| Mode | Hit@1 | Hit@3 | Hit@5 | AvgMs |
|---|---:|---:|---:|---:|
| dense_only | 0.417 | 0.833 | 0.833 | 37.7 |
| dense_filtered | 0.583 | 0.750 | 0.750 | 79.3 |
| bm25_only | 0.500 | 0.667 | 0.750 | 3.1 |
| hybrid | 0.583 | 0.833 | 0.917 | 34.9 |
| hybrid_filtered | 0.667 | 0.750 | 0.917 | 40.0 |

## Step 4 (query-type heuristic)
The implementation uses 60/40 dense/BM25 weights for symbol queries and 50/50 for natural-language queries.

| Mode | Hit@1 | Hit@3 | Hit@5 | AvgMs |
|---|---:|---:|---:|---:|
| dense_only | 0.417 | 0.833 | 0.833 | 58.0 |
| dense_filtered | 0.583 | 0.750 | 0.750 | 72.1 |
| bm25_only | 0.500 | 0.667 | 0.750 | 2.2 |
| hybrid | 0.583 | 0.833 | 0.917 | 28.0 |
| hybrid_filtered | 0.667 | 0.750 | 0.917 | 28.6 |
| hybrid_full | 0.667 | 0.750 | 0.917 | 39.7 |

Final application default: `hybrid_full`.
