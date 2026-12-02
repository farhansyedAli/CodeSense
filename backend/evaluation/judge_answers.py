"""
Phase C, part 2: judge the generated answers.

Rubric and judge settings follow the R&D report (Section 3.4): 1-5 scale,
LLM judge, temperature 0, JSON output. Deviations: the expected answer is the
gold function's source code (no hand-written answers), and a 'grounded' flag is added.

Usage (from backend/, main venv):
    python -m evaluation.judge_answers --limit 3      # trial
    python -m evaluation.judge_answers                # all
"""
import argparse
import json
import re
import statistics
import time
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq

from app.config import settings
from app.services.llm_service import _extract_text
from evaluation.evaluate_embedding_models import GT, REPOS_DIR

HERE = Path(__file__).parent
ANSWERS = HERE / "results" / "phase_c_answers.json"
OUT = HERE / "results" / "phase_c_judged.json"
SUMMARY = HERE / "results" / "phase_c_downstream.json"

JUDGE_PROMPT = """You are grading an answer about a Python codebase.

You receive: a question, the EXPECTED source code (the function that correctly answers it), the code snippets that were shown to the answering assistant, and the CANDIDATE answer.

Score the candidate on this five-point scale:
5. Completely correct. Names the correct file and function and explains the behaviour accurately.
4. Mostly correct. Names the right file and function but contains a minor error or missing detail.
3. Partially correct. Identifies the general area but not the specific file or function, or makes a claim only loosely supported by the code.
2. Mostly wrong. Mentions related concepts but misses the key answer.
1. Completely wrong, hallucinated, or irrelevant.

Also decide "grounded": true only if every concrete claim in the candidate (function names, behaviour) is supported by the SHOWN SNIPPETS. If the candidate relies on knowledge that the snippets do not show, grounded is false.

Reply with JSON only, no other text:
{"score": <1-5 integer>, "grounded": <true or false>, "reason": "<one sentence>"}"""


def read_lines(repo, file, start, end, limit=None):
    path = REPOS_DIR / repo / file
    lines = path.read_text(encoding="utf-8", errors="ignore").split("\n")
    text = "\n".join(lines[start - 1:end])
    return text[:limit] if limit else text


def judge(llm, q, rec):
    gold = "\n\n".join(
        f"# {g['file']}:{g['start_line']}-{g['end_line']}\n" + read_lines(q["repo"], g["file"], g["start_line"], g["end_line"], 3000)
        for g in q["gold"]
    )
    shown = "\n\n".join(
        f"[{i}] {r['file']}:{r['start_line']}-{r['end_line']}\n" + read_lines(q["repo"], r["file"], r["start_line"], r["end_line"], settings.llm_max_chunk_chars)
        for i, r in enumerate(rec["retrieved"], 1)
    )
    msg = (f"QUESTION:\n{q['question']}\n\nEXPECTED SOURCE:\n{gold}\n\n"
           f"SHOWN SNIPPETS:\n{shown}\n\nCANDIDATE ANSWER:\n{rec['answer']}")
    last = None
    for wait in (0, 10, 30, 60):
        time.sleep(wait)
        try:
            text = _extract_text(llm.invoke([SystemMessage(content=JUDGE_PROMPT), HumanMessage(content=msg)]).content)
            m = re.search(r"\{.*\}", text, re.S)
            d = json.loads(m.group(0))
            score = int(d["score"])
            assert 1 <= score <= 5
            return {"score": score, "grounded": bool(d["grounded"]), "reason": str(d.get("reason", ""))[:300]}, None
        except Exception as e:
            last = f"{type(e).__name__}: {str(e)[:200]}"
            print(f"      retry: {last[:100]}")
    return None, last


def summarise(judged):
    by_model = {}
    for rec in judged.values():
        if rec.get("score") is None:
            continue
        by_model.setdefault(rec["model"], []).append(rec)
    out = {}
    for model, recs in by_model.items():
        def mean(rs):
            return round(statistics.mean(r["score"] for r in rs), 2) if rs else None
        hit = [r for r in recs if r["gold_in_top5"]]
        miss = [r for r in recs if not r["gold_in_top5"]]
        out[model] = {
            "n": len(recs), "mean_score": mean(recs),
            "mean_when_gold_retrieved": mean(hit), "n_gold_retrieved": len(hit),
            "mean_when_gold_missed": mean(miss), "n_gold_missed": len(miss),
            "grounded_rate": round(sum(r["grounded"] for r in recs) / len(recs), 2),
            "score_counts": {s: sum(1 for r in recs if r["score"] == s) for s in (1, 2, 3, 4, 5)},
        }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="first N answers per run (trial)")
    args = ap.parse_args()

    llm = ChatGroq(model=settings.groq_model, api_key=settings.groq_api_key,
                   temperature=0, max_tokens=settings.llm_max_tokens,
                   timeout=settings.llm_timeout_seconds, max_retries=1)
    gt = json.loads(GT.read_text(encoding="utf-8"))
    qs = {q["id"]: q for q in gt["queries"]}
    answers = json.loads(ANSWERS.read_text(encoding="utf-8"))["answers"]
    judged = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}

    done = 0
    for key, rec in answers.items():
        if judged.get(key, {}).get("score") is not None:
            continue
        if args.limit and done >= args.limit:
            break
        res, err = judge(llm, qs[rec["query_id"]], rec)
        judged[key] = {"model": rec["model"], "query_id": rec["query_id"],
                       "gold_in_top5": rec["gold_in_top5"], "error": err,
                       **(res or {"score": None, "grounded": None, "reason": ""})}
        OUT.write_text(json.dumps(judged, indent=2), encoding="utf-8")
        print(f"   {key}: score={judged[key]['score']} grounded={judged[key]['grounded']}", flush=True)
        done += 1
        time.sleep(3)

    summary = {"judge_model": settings.groq_model, "temperature": 0,
               "rubric": "R&D report Section 3.4 (verbatim)",
               "note": "judge = same model as answerer (as in R&D report); expected answer = gold source code",
               "results": summarise(judged)}
    SUMMARY.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary["results"], indent=2))


if __name__ == "__main__":
    main()