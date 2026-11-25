"""Build a blind spot-check sheet for the Phase C judge (6 targeted answers)."""
import json
import random
from pathlib import Path

RES = Path("evaluation/results")
OUT = RES / "spotcheck"

PICKS = [
    ("all-MiniLM-L6-v2", "req-02"),
    ("all-MiniLM-L6-v2", "fl-08"),
    ("BAAI/bge-small-en-v1.5", "req-04"),
    ("BAAI/bge-small-en-v1.5", "req-05"),
    ("jinaai/jina-embeddings-v2-base-code", "fl-02"),
    ("jinaai/jina-embeddings-v2-base-code", "req-07"),
]


def load(name):
    d = json.load(open(RES / name, encoding="utf-8"))
    if isinstance(d, dict):
        for k in ("answers", "judged"):
            if k in d:
                d = d[k]
                break
    return list(d.values()) if isinstance(d, dict) else d


def first(d, keys, default=None):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def get_repo(qid):
    from evaluation.evaluate_embedding_models import GT
    gt = json.loads(GT.read_text(encoding="utf-8"))
    return {x["id"]: x for x in gt["queries"]}[qid]["repo"]


def render_snippet(i, s, repo):
    """Same text the judge saw: read from the pinned repo, same char limit."""
    from app.config import settings
    from evaluation.judge_answers import read_lines
    text = read_lines(repo, s["file"], s["start_line"], s["end_line"],
                      settings.llm_max_chunk_chars)
    return f"[{i}] {s['file']}:{s['start_line']}-{s['end_line']}\n{text}"


def get_gold(qid):
    """Same logic as judge_answers.judge(): gold source read from the pinned repos."""
    from evaluation.evaluate_embedding_models import GT
    from evaluation.judge_answers import read_lines
    gt = json.loads(GT.read_text(encoding="utf-8"))
    q = {x["id"]: x for x in gt["queries"]}[qid]
    return "\n\n".join(
        f"# {g['file']}:{g['start_line']}-{g['end_line']}\n"
        + read_lines(q["repo"], g["file"], g["start_line"], g["end_line"], 3000)
        for g in q["gold"]
    )


def main():
    answers = {(a["model"], a["query_id"]): a for a in load("phase_c_answers.json")}
    judged = {(j.get("model"), j["query_id"]): j for j in load("phase_c_judged.json")}

    picks = list(PICKS)
    random.Random(9).shuffle(picks)
    OUT.mkdir(exist_ok=True)

    sheet = ["# Spot-check sheet (blind)\n",
             "For each case: read the question, the gold function and the answer, "
             "then give a score 1-5 using the rubric, and say whether every claim "
             "is supported by the retrieved snippets (yes/no).\n"]
    key = {}
    for n, (model, qid) in enumerate(picks):
        label = "ABCDEF"[n]
        a = answers[(model, qid)]
        j = judged.get((model, qid), {})
        key[label] = {"model": model, "query_id": qid,
                      "gold_in_top5": a["gold_in_top5"],
                      "judge_score": j.get("score"),
                      "judge_grounded": j.get("grounded")}
        snippets = "\n\n".join(render_snippet(i + 1, s, get_repo(qid))
                               for i, s in enumerate(a["retrieved"]))
        sheet += [f"\n---\n## Case {label}\n",
                  f"**Question:** {a['question']}\n",
                  f"**Gold function (source):**\n```python\n{get_gold(qid)}\n```\n",
                  f"**Retrieved snippets shown to the LLM:**\n```\n{snippets}\n```\n",
                  f"**Answer:**\n\n{a['answer']}\n",
                  "**Your score (1-5):** ____   **All claims supported by snippets (yes/no):** ____\n"]

    (OUT / "sheet_blind.md").write_text("\n".join(sheet), encoding="utf-8")
    (OUT / "key_private.json").write_text(json.dumps(key, indent=2), encoding="utf-8")
    print("wrote", OUT / "sheet_blind.md", "and", OUT / "key_private.json")


if __name__ == "__main__":
    main()