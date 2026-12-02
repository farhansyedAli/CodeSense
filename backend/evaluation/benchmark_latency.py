"""
Controlled latency comparison of MiniLM and BGE-small on identical chunks.

Usage (from backend/, main venv, laptop plugged in, other apps closed):
    python -m evaluation.benchmark_latency
    python -m evaluation.benchmark_latency --chunker function_level
"""
import argparse
import json
import os
import platform
import statistics
import time
from datetime import datetime
from pathlib import Path

import torch

from indexing.embedder import load_embedding_model
from indexing.pipeline import INDEXES_DIR

HERE = Path(__file__).parent
OUT = HERE / "results" / "latency_controlled.json"
MODELS = ["all-MiniLM-L6-v2", "BAAI/bge-small-en-v1.5"]
BATCH = 32


def sample_texts(chunker, n):
    suffix = "" if chunker == "function_level" else f"_{chunker}"
    cache = INDEXES_DIR / f"_eval_cache{suffix}"
    texts = []
    for repo in ("requests", "flask"):
        chunks = json.loads((cache / f"chunks_{repo}.json").read_text(encoding="utf-8"))
        step = max(1, len(chunks) // (n // 2))
        texts += [c["embed_text"] for c in chunks[::step][: n // 2]]
    return texts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunker", default="greedy_sibling_merge")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--rounds", type=int, default=5)
    args = ap.parse_args()

    texts = sample_texts(args.chunker, args.n)
    print(f"{len(texts)} chunks ({args.chunker}), {sum(len(t) for t in texts)} characters")

    models, load_s = {}, {}
    for name in MODELS:
        t0 = time.perf_counter()
        models[name] = load_embedding_model(name)
        load_s[name] = round(time.perf_counter() - t0, 2)
        models[name].encode(texts[:BATCH])          # warm-up, not timed

    times = {name: [] for name in MODELS}
    for r in range(args.rounds):
        order = MODELS if r % 2 == 0 else MODELS[::-1]
        for name in order:
            t0 = time.perf_counter()
            models[name].encode(texts, batch_size=BATCH)
            times[name].append(round(time.perf_counter() - t0, 2))
            print(f"   round {r + 1} {name}: {times[name][-1]}s", flush=True)

    gt = json.loads((HERE / "ground_truth.json").read_text(encoding="utf-8"))
    questions = [q["question"] for q in gt["queries"]]
    query_ms = {}
    for name in MODELS:
        runs = []
        for q in questions:
            t0 = time.perf_counter()
            models[name].encode_queries([q])
            runs.append((time.perf_counter() - t0) * 1000)
        query_ms[name] = round(statistics.median(runs), 1)

    base, cand = MODELS
    med = {n: statistics.median(times[n]) for n in MODELS}
    spread = {n: round((max(times[n]) - min(times[n])) / med[n], 2) for n in MODELS}
    res = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "chunker": args.chunker, "n_chunks": len(texts), "batch_size": BATCH,
        "rounds": args.rounds, "round_times_s": times,
        "median_s": {n: round(med[n], 2) for n in MODELS},
        "spread_fraction_of_median": spread,
        "ratio_median": round(med[cand] / med[base], 2),
        "ratio_best_case": round(min(times[cand]) / min(times[base]), 2),
        "model_load_s": load_s, "query_ms_median": query_ms,
        "env": {"cpu_count": os.cpu_count(), "torch_threads": torch.get_num_threads(),
                "torch": torch.__version__, "python": platform.python_version(),
                "platform": platform.platform()},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("median_s", "spread_fraction_of_median",
          "ratio_median", "ratio_best_case", "model_load_s", "query_ms_median")}, indent=2))
    print("3x rule:", "PASS" if res["ratio_median"] <= 3 else "FAIL", f"(ratio {res['ratio_median']}x)")


if __name__ == "__main__":
    main()