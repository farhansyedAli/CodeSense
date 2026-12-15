"""
Phase A: isolated benchmarks (load correctness, latency, memory, dimension).

Usage (from backend/, main venv):
    python -m evaluation.benchmark_embedding_models
    python -m evaluation.benchmark_embedding_models --models all-MiniLM-L6-v2
"""
import argparse
import json
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import psutil

from indexing.embedder import REGISTRY, load_embedding_model
from indexing.pipeline import chunk_repository, EMBED_CHAR_LIMIT

HERE = Path(__file__).parent
OUT = HERE / "results" / "phase_a_isolated.json"
REPOS_DIR = Path.home() / "Desktop" / "codesense_eval_repos"

SNIPPETS = [
    "def add(a, b):\n    return a + b",
    "def sum_two(x, y):\n    return x + y",
    "import os\nos.remove(path)",
]


def sample_chunks(n=100):
    chunks = [c for c in chunk_repository(REPOS_DIR / "requests")
              if c["chunk_type"] in ("func", "class")]
    chunks.sort(key=lambda c: (c["file_path"], c["start_line"]))  # deterministic
    step = max(1, len(chunks) // n)
    return [c["code"][:EMBED_CHAR_LIMIT] for c in chunks[::step][:n]]


class PeakRSS:
    """Samples RSS of this process and its children in a background thread."""

    def __init__(self):
        self.proc = psutil.Process()
        self.peak = 0
        self._stop = threading.Event()

    def _run(self):
        while not self._stop.is_set():
            try:
                total = self.proc.memory_info().rss
                for ch in self.proc.children(recursive=True):
                    try:
                        total += ch.memory_info().rss
                    except psutil.Error:
                        pass
                self.peak = max(self.peak, total)
            except psutil.Error:
                pass
            time.sleep(0.05)

    def __enter__(self):
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        self.t.join()


def worker(name: str) -> dict:
    spec = REGISTRY[name]
    res = {"model": name, "expected_dim": spec.dim, "loader": spec.loader}
    texts = sample_chunks(100)
    mb = 1024 * 1024
    proc = psutil.Process()

    with PeakRSS() as peak:
        t0 = time.perf_counter()
        model = load_embedding_model(name)
        res["load_s"] = round(time.perf_counter() - t0, 2)
        res["rss_after_load_mb"] = round(proc.memory_info().rss / mb)

        v = model.encode(SNIPPETS)
        res["dim"] = int(v.shape[1])
        res["finite"] = bool(np.isfinite(v).all())
        res["similar"] = round(float(v[0] @ v[1]), 3)
        res["unrelated"] = round(float(v[0] @ v[2]), 3)

        # Latency: median of 3 runs over 100 chunks
        runs = []
        for _ in range(3):
            t0 = time.perf_counter()
            model.encode(texts)
            runs.append(time.perf_counter() - t0)
        res["wall_s_per_100"] = round(statistics.median(runs), 2)

        # Subprocess models reload on every call: subtract one tiny call's cost
        if spec.loader == "subprocess_venv":
            t0 = time.perf_counter()
            model.encode(SNIPPETS[:1])
            overhead = time.perf_counter() - t0
            res["subprocess_overhead_s"] = round(overhead, 2)
            res["encode_s_per_100"] = round(max(res["wall_s_per_100"] - overhead, 0.01), 2)
        else:
            res["encode_s_per_100"] = res["wall_s_per_100"]

        # Single query latency
        qt = []
        for _ in range(5):
            t0 = time.perf_counter()
            model.encode_queries(["function that sums two numbers"])
            qt.append(time.perf_counter() - t0)
        res["query_ms_median"] = round(statistics.median(qt) * 1000)
        if spec.loader == "subprocess_venv":
            res["query_ms_median"] = None  # includes model reload; not meaningful

    res["peak_rss_mb"] = round(peak.peak / mb)
    return res


def judge(r: dict, base_encode_s: float) -> dict:
    checks = {
        "no_nan_inf": r["finite"],
        "dim_matches": r["dim"] == r["expected_dim"],
        "similar_gt_0.7": r["similar"] > 0.7,
        "unrelated_lt_0.7": r["unrelated"] < 0.7,
        "latency_le_3x_minilm": r["encode_s_per_100"] <= 3 * base_encode_s,
        "peak_rss_le_2gb": r["peak_rss_mb"] <= 2048,
    }
    if r.get("query_ms_median") is not None:
        checks["query_lt_500ms"] = r["query_ms_median"] < 500
    return checks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=list(REGISTRY))
    ap.add_argument("--worker", default=None)
    args = ap.parse_args()

    if args.worker:  # child mode: print one JSON line
        print("RESULT_JSON " + json.dumps(worker(args.worker)))
        return

    results = []
    for name in args.models:
        print(f"\n=== {name}")
        r = subprocess.run(
            [sys.executable, "-m", "evaluation.benchmark_embedding_models", "--worker", name],
            capture_output=True, text=True,
        )
        line = next((l for l in r.stdout.splitlines() if l.startswith("RESULT_JSON ")), None)
        if r.returncode != 0 or line is None:
            print("   FAILED:", r.stderr[-400:])
            results.append({"model": name, "error": r.stderr[-800:]})
            continue
        res = json.loads(line[len("RESULT_JSON "):])
        results.append(res)
        print(f"   dim={res['dim']} similar={res['similar']} unrelated={res['unrelated']} "
              f"encode={res['encode_s_per_100']}s/100 peak={res['peak_rss_mb']}MB")

    base = next((r for r in results if r.get("model") == "all-MiniLM-L6-v2" and "error" not in r), None)
    if base:
        for r in results:
            if "error" not in r:
                r["checks"] = judge(r, base["encode_s_per_100"])
                r["phase_a_pass"] = all(r["checks"].values())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"results": results}, indent=2), encoding="utf-8")
    print(f"\nWrote {OUT}")
    for r in results:
        if "checks" in r:
            failed = [k for k, v in r["checks"].items() if not v]
            print(f"{r['model']:42s} {'PASS' if r['phase_a_pass'] else 'FAIL: ' + ', '.join(failed)}")


if __name__ == "__main__":
    main()