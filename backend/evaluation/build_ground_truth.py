"""
Resolve ground_truth_spec.json (file + symbol labels) into ground_truth.json
(file + exact line ranges) using CodeSense's own chunker.

Usage (from backend/, venv active):
    python -m evaluation.build_ground_truth
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from indexing.pipeline import chunk_repository

HERE = Path(__file__).parent
SPEC = HERE / "ground_truth_spec.json"
OUT = HERE / "ground_truth.json"
DEFAULT_REPOS_DIR = Path.home() / "Desktop" / "codesense_eval_repos"


def git_head(repo_path: Path) -> str:
    r = subprocess.run(
        ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
        capture_output=True, text=True,
    )
    return r.stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos-dir", default=str(DEFAULT_REPOS_DIR))
    args = ap.parse_args()
    repos_dir = Path(args.repos_dir)

    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    problems = 0
    chunks_by_repo = {}

    for name, info in spec["repos"].items():
        path = repos_dir / name
        head = git_head(path)
        if head != info["commit"]:
            print(f"FAIL {name}: HEAD {head[:10]} != pinned {info['commit'][:10]}")
            problems += 1
        chunks = [c for c in chunk_repository(path) if c["chunk_type"] in ("func", "class")]
        chunks_by_repo[name] = chunks
        print(f"{name}: {len(chunks)} function/class chunks at {head[:10]}")

    resolved = []
    for q in spec["queries"]:
        print(f"\n{q['id']} [verified={q['verified']}]: {q['question']}")
        gold = []
        for g in q["gold"]:
            hits = [
                c for c in chunks_by_repo[q["repo"]]
                if c["file_path"] == g["file"] and c["name"] == g["symbol"]
            ]
            if len(hits) != 1:
                print(f"   FAIL {g['file']}::{g['symbol']} matched {len(hits)} chunks")
                problems += 1
                continue
            c = hits[0]
            first_line = c["code"].split("\n")[0].strip()
            n_lines = c["end_line"] - c["start_line"] + 1
            print(f"   OK   {c['file_path']}:{c['start_line']}-{c['end_line']} ({n_lines} lines)  {first_line}")
            gold.append({
                "file": c["file_path"],
                "start_line": c["start_line"],
                "end_line": c["end_line"],
                "symbol": g["symbol"],
            })
        resolved.append({
            "id": q["id"], "repo": q["repo"], "intent": q["intent"],
            "verified": q["verified"], "question": q["question"], "gold": gold,
        })

    n_verified = sum(1 for q in resolved if q["verified"])
    print(f"\n{len(resolved)} queries, {n_verified} verified, {problems} problems")

    if problems:
        print("Not writing ground_truth.json until all problems are fixed.")
        sys.exit(1)

    out = {
        "version": 1,
        "note": spec["note"],
        "repos": spec["repos"],
        "queries": resolved,
    }
    OUT.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()