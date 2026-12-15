"""
Phase C, part 1: generate LLM answers from each model's top-5 retrieved chunks.

Reuses the app's own prompt and context builder, and Phase B's cached chunks and
embeddings (run Phase B first). Judging is a separate step.

Usage (from backend/, main venv):
    python -m evaluation.generate_answers --models all-MiniLM-L6-v2 --limit 2   # trial
    python -m evaluation.generate_answers                                       # all
"""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from langchain_core.messages import HumanMessage, SystemMessage

from app.config import settings
from app.services.llm_service import SYSTEM_PROMPT, _extract_text, _get_llm, build_context
from evaluation.evaluate_embedding_models import CACHE, GT, is_hit, slug

OUT = Path(__file__).parent / "results" / "phase_c_answers.json"
DEFAULT_MODELS = [
    "all-MiniLM-L6-v2",
    "BAAI/bge-small-en-v1.5",
    "jinaai/jina-embeddings-v2-base-code",
]
TOP_K = settings.llm_top_k
DELAY_S = 3


def retrieve(name, gt):
    """Top-K chunks per query from Phase B's cache."""
    chunks = {r: json.loads((CACHE / f"chunks_{r}.json").read_text(encoding="utf-8"))
              for r in gt["repos"]}
    emb = {r: np.load(CACHE / f"emb_{slug(name)}_{r}.npy") for r in gt["repos"]}
    qv = np.load(CACHE / f"q_{slug(name)}.npy")
    out = {}
    for qi, q in enumerate(gt["queries"]):
        scores = emb[q["repo"]] @ qv[qi]
        top = np.argsort(-scores)[:TOP_K]
        out[q["id"]] = [chunks[q["repo"]][j] for j in top]
    return out


def ask(llm, question, snippets):
    msgs = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=f"Question: {question}\n\n"
                             f"Retrieved code snippets:\n\n{build_context(snippets)}"),
    ]
    last = None
    for wait in (0, 10, 30, 60):
        time.sleep(wait)
        try:
            return _extract_text(llm.invoke(msgs).content), None
        except Exception as e:  # rate limit, timeout, etc.
            last = f"{type(e).__name__}: {str(e)[:300]}"
            print(f"      retry after error: {last[:120]}")
    return "", last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=DEFAULT_MODELS)
    ap.add_argument("--limit", type=int, default=None, help="first N queries only (trial)")
    args = ap.parse_args()

    llm = _get_llm()
    if llm is None:
        raise SystemExit("GROQ_API_KEY not set in backend/.env")

    gt = json.loads(GT.read_text(encoding="utf-8"))
    queries = gt["queries"][: args.limit] if args.limit else gt["queries"]
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"answers": {}}
    OUT.parent.mkdir(parents=True, exist_ok=True)

    for name in args.models:
        print(f"\n=== {name}")
        top = retrieve(name, gt)
        for q in queries:
            key = f"{name}|{q['id']}"
            if data["answers"].get(key, {}).get("answer"):
                continue
            chunks = top[q["id"]]
            snippets = [{
                "file": c["file_path"], "start_line": c["start_line"],
                "end_line": c["end_line"], "name": c["name"],
                "chunk_type": c["chunk_type"], "code": c["code"],
            } for c in chunks]
            answer, err = ask(llm, q["question"], snippets)
            data["answers"][key] = {
                "model": name, "query_id": q["id"], "question": q["question"],
                "gold_in_top5": any(is_hit(c, q["gold"]) for c in chunks),
                "retrieved": [{"file": s["file"], "start_line": s["start_line"],
                               "end_line": s["end_line"], "name": s["name"]} for s in snippets],
                "answer": answer, "error": err,
            }
            data["config"] = {
                "date": datetime.now().isoformat(timespec="seconds"),
                "answer_model": settings.groq_model, "temperature": settings.llm_temperature,
                "top_k": TOP_K, "max_chunk_chars": settings.llm_max_chunk_chars,
                "prompt": "app SYSTEM_PROMPT (llm_service.py)",
            }
            OUT.write_text(json.dumps(data, indent=2), encoding="utf-8")
            status = "ERROR" if err else f"ok ({len(answer)} chars), gold_in_top5={data['answers'][key]['gold_in_top5']}"
            print(f"   {q['id']}: {status}", flush=True)
            time.sleep(DELAY_S)

    print(f"\nWrote {OUT}")


if __name__ == "__main__":
    main()