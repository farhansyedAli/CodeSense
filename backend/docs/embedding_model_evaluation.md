# Embedding Model Evaluation (FYP-9)

**Project:** CodeSense
**Ticket:** FYP-9, "R&D: Evaluate code-specialized embedding models against the all-MiniLM-L6-v2 baseline"
**Author:** Syed Farhan Ali Shah
**Branch:** `feature/FYP-9-embedding-eval`
**Date:** 26 November 2026
**Status:** Evaluation complete. Final model decision pending supervisor review (see Section 7). it is done today on 27/11/2026.
**Decision:** BGE-small (see Section 7).

---

## 1. Summary

We compared four alternatives against the current baseline `all-MiniLM-L6-v2` (MiniLM) for retrieving code chunks from natural-language questions. We tested retrieval quality on a 20-query ground truth (Phase B), and downstream answer quality for the two best models plus the baseline (Phase C).

- **No model satisfies every win condition.** The only model with a clear retrieval advantage, Jina-code, fails the latency rule (3x MiniLM).
- **Jina-code leads retrieval.** Weighted score 0.725 vs 0.555 for MiniLM. Recall@5 is 0.95 vs 0.65.
- **BGE-small is a close second** (weighted 0.660) at a lower cost. Jina's lead over BGE-small is about 1.3 queries' worth, so it is within the noise of a 20-query set.
- **UniXcoder did not beat MiniLM** (0.545 vs 0.555, which is noise) at about 20x the Phase A encode cost.
- **GraphCodeBERT scored 0** in the configuration tested (CLS pooling, no fine-tuning).
- **Downstream answer quality** (mean judge score, 1-5): Jina 4.60, BGE-small 4.40, MiniLM 4.10. The gaps are small and mostly restate the retrieval result.
- **Decision:** the choice between Jina-code, BGE-small and staying on MiniLM depends on whether the latency rule can be relaxed. That is a supervisor/team decision and this document does not relax it.

---

## 2. Scope and models

**Question:** does a code-specialised or stronger embedding model retrieve the right function more often than MiniLM, at an acceptable cost?

**Tested:**

| Model | Notes |
|---|---|
| `all-MiniLM-L6-v2` | Baseline. 256-token limit. |
| `BAAI/bge-small-en-v1.5` | Query-side instruction prefix added. 512 tokens. |
| `jinaai/jina-embeddings-v2-base-code` | Needs `trust_remote_code=True`. Runs in a separate Python 3.11 venv (`venv_jina`) through a subprocess worker. |
| `microsoft/unixcoder-base` | 768 dimensions. |
| `microsoft/graphcodebert-base` | CLS pooling, no fine-tuning. Loader is named `roberta_cls`. The assignment suggested `roberta_mean_pool`, but mean pooling was the configuration that failed. |

**Dropped before testing (from Hugging Face metadata):**

| Model | Parameters | Size | Reason |
|---|---|---|---|
| `BAAI/bge-code-v1` | 1.54B | 6.19 GB | Far over the 2 GB RAM limit |
| `nomic-ai/nomic-embed-code` | 7.07B | 28.3 GB | Far over the 2 GB RAM limit |

The "768 dimensions" listed for these two in the assignment was wrong or unverified. They were excluded on size alone and were never run.

**Win condition (from the assignment):** a model wins only if all of these hold:

1. Weighted retrieval score strictly above MiniLM (weighted = 0.5 x R@1 + 0.3 x R@5 + 0.2 x R@10).
2. Recall@5 not down more than 2 points vs MiniLM.
3. Precision@5 not down more than 5 points vs MiniLM.
4. Encode latency at most 3x MiniLM.
5. Peak RSS at most 2 GB.
6. Query embedding under 500 ms.
7. Downstream answer score at least MiniLM's.

If no model satisfies all of them, MiniLM stays and the result is documented.

---

## 3. Method

### 3.1 Phase A: isolated load, latency and memory

- Input: 100 chunks of the `requests` repository, using the **old 2048-character chunks** (made before the current chunker was adopted).
- Metric: median of 3 encoding runs, peak resident memory, and two sanity checks on cosine similarity (a similar pair should score above 0.7, an unrelated pair below 0.7).
- MiniLM took 7.22 s per 100 chunks, so the 3x cap is 21.7 s.
- Note: part of the latency gap comes from unequal input length. MiniLM truncates at 256 tokens, while the other models accept 512 or more.

### 3.2 Phase B: retrieval on a 20-query ground truth

- **Queries:** 20 function-level questions, 10 on `requests` and 10 on `flask`.
- **Labels:** file plus symbol. Line ranges are resolved by `build_ground_truth.py`. A **hit** is a retrieved chunk in the same file whose line range overlaps a gold range.
- **Pinned repositories:** `requests` at commit `3c7baaa05ab4aa49cc819ce3a819d260de19c157`, `flask` at commit `49943b5a94413a530761350f04e896f76e8d620e`.
- **Chunking:** one chunking pass using the `function_level` chunker, with MiniLM's tokenizer at a 256-token budget (1649 chunks for `requests`, 2529 for `flask`). The **same chunks are used for every model**. The embedded text is a header plus the code.
- **Indexing:** chunks and embeddings were built by the evaluation runner and stored in an evaluation cache (`data/indexes/_eval_cache/`), not through the application's `index_repository`, so that every model scores the identical chunk list.
- **Metrics:** Recall@1, Recall@5, Recall@10, Precision@5, MRR, and the weighted score above.
- **Labels after review:** req-01 also accepts `prepare_request`. req-06 also accepts `get_connection_with_tls_context`. The fl-05 question was rewritten. req-08 and fl-10 were reworded. req-01 and req-06 are slightly easier to hit, which affects all models equally.

**Provenance of the labels.** The labels were drafted by an LLM and reviewed by a second team member. The author spot-checked four of them against the source (fl-04, req-06, req-01, fl-05). It was not confirmed whether the reviewer used an AI tool. The labels should not be described as hand-verified in full.

### 3.3 Phase C: downstream answer quality

- **Models:** Jina-code and BGE-small (the top two by weighted score), plus MiniLM for a three-way comparison. 60 answers in total (20 per model).
- **Answering:** the top 5 chunks from the Phase B caches go to the application's own `SYSTEM_PROMPT` and `build_context` (from `app/services/llm_service.py`). Model `openai/gpt-oss-120b` through Groq, temperature 0.1, 2000 characters per chunk.
- **Judging:** the same `openai/gpt-oss-120b`, temperature 0, JSON output `{score, grounded, reason}`. Judge input is the question, the gold function's source code, the snippets shown to the answerer, and the candidate answer.
- **Rubric** (from the R&D report, Section 3.4):

| Score | Meaning |
|---|---|
| 5 | Completely correct. Names the correct file and function and explains the behaviour accurately. |
| 4 | Mostly correct. Names the right file and function but has a minor error or missing detail. |
| 3 | Partially correct. Right general area but not the specific file or function, or a claim only loosely supported by the code. |
| 2 | Mostly wrong. Mentions related concepts but misses the key answer. |
| 1 | Completely wrong, hallucinated, or irrelevant. |

- **Extra flag:** `grounded` is true only if every concrete claim in the answer is supported by the snippets shown to the answerer. It is a claim-level flag, so one extra detail makes it false.
- **Split:** results are reported overall and split by `gold_in_top5` (whether the gold function was among the 5 chunks shown), because `requests` and `flask` are probably in the LLM's training data and the model can answer correctly from memory when retrieval fails.

**Deviations from the R&D report's method:**

1. The expected answer is the gold function's source code, not a hand-written answer.
2. The judge prompt was written for this evaluation. The original was not available.
3. A `grounded` flag was added.
4. The query set, chunker and embedded text differ from the R&D report. Its 3.95 score is therefore **not** a valid target for these numbers. The assignment's criterion "at least 3.95" is reworded to "at least MiniLM's score in this run".
5. As in the R&D report, the judge and the answerer are the same model.

---

## 4. Results

### 4.1 Phase A: isolated benchmark

| Model | Similar pair | Unrelated pair | Encode s / 100 chunks | vs MiniLM | Peak RSS | Failed rules |
|---|---|---|---|---|---|---|
| MiniLM | 0.720 | -0.008 | 7.22 | 1.0x | 702 MB | none |
| UniXcoder | 0.606 | 0.089 | 143.56 | 19.9x | 1045 MB | similar < 0.7, latency |
| BGE-small | 0.724 | 0.515 | 32.47 | 4.5x | 925 MB | latency |
| GraphCodeBERT | 0.947 | 0.719 | 197.79 | 27.4x | 1317 MB | unrelated > 0.7, latency |
| Jina-code | 0.744 | 0.059 | 75.19 | 10.4x | 1799 MB | latency |

Notes:

- Phase A used old 2048-character chunks. A second, uncontrolled latency indication comes from the Phase B embedding wall-clock times on the real 256-token workload (both repos, 4178 chunks, length-sorted batching, model load excluded): MiniLM about 5.8 min, BGE-small about 11.9 min (2.0x), UniXcoder about 40.7 min (7.0x), GraphCodeBERT about 149 min (25.7x). Jina-code was not timed, because it runs as one subprocess call with no progress output. These runs were made at different times on the same laptop, so they are indicative only.
- Controlled latency on the shipped workload (`benchmark_latency.py`, `results/latency_controlled.json`): 200 chunks from the `greedy_sibling_merge` chunker (100 per repo), batch size 32, model load excluded, 5 alternating rounds after a warm-up. Median 98.08 s for MiniLM and 193.23 s for BGE-small, a ratio of **1.97x** (best case 1.99x, spread 2% and 3% of the median). Single-query median: 90.5 ms and 196.7 ms. A ratio near 2x is consistent with BGE-small having 12 transformer layers against 6 in MiniLM, at the same hidden size. Phase A's 4.5x is higher mainly because its 2048-character chunks were truncated at 256 tokens for MiniLM but at 512 for BGE-small, so BGE-small processed more text. Absolute times in this run were slower than in earlier runs on the same laptop (probably power throttling), so only the ratios should be used.
- Jina's subprocess reloads the model on every call, so it cannot serve queries as built. A persistent worker would be needed.
- Query-embedding latency (single query, warm model, median of 5): MiniLM 17 ms, BGE-small 63 ms, UniXcoder 94 ms, GraphCodeBERT 108 ms. All are far under the 500 ms limit. Jina-code was not measured, because its subprocess reloads the model on every call. The exact values are in `phase_a_isolated.json`.
- The Phase A script is out of date. It imports names that the new chunker removed. The saved results remain valid.

### 4.2 Phase B: retrieval (20 queries)

| Model | R@1 | R@5 | R@10 | P@5 | MRR | Weighted |
|---|---|---|---|---|---|---|
| MiniLM (baseline) | 0.40 | 0.65 | 0.80 | 0.22 | 0.529 | 0.555 |
| BGE-small | 0.55 | 0.75 | 0.80 | 0.33 | 0.651 | 0.660 |
| **Jina-code** | 0.50 | **0.95** | **0.95** | **0.45** | **0.679** | **0.725** |
| UniXcoder | 0.35 | 0.70 | 0.80 | 0.32 | 0.509 | 0.545 |
| GraphCodeBERT | 0 | 0 | 0 | 0 | 0 | 0 |

Per-query rank of the first correct chunk (MiniLM / BGE-small / Jina; "miss" means not in the top 20):

| Query | Ranks | Query | Ranks |
|---|---|---|---|
| req-01 | 2 / 1 / 1 | fl-01 | 1 / 1 / 1 |
| req-02 | 20 / 9 / 3 | fl-02 | miss / miss / miss |
| req-03 | 1 / 1 / 3 | fl-03 | 1 / 1 / 1 |
| req-04 | miss / 19 / 3 | fl-04 | miss / 2 / 2 |
| req-05 | 4 / 11 / 1 | fl-05 | 3 / 1 / 2 |
| req-06 | 7 / 16 / 2 | fl-06 | 1 / 1 / 1 |
| req-07 | 1 / 1 / 1 | fl-07 | 1 / 1 / 1 |
| req-08 | 2 / 1 / 2 | fl-08 | 7 / 2 / 1 |
| req-09 | 1 / 1 / 3 | fl-09 | 1 / 1 / 1 |
| req-10 | 2 / 2 / 1 | fl-10 | 6 / 5 / 4 |

Findings:

- **Jina-code** is the most consistent. Apart from fl-02, its worst rank is 4. Its R@1 gap against BGE-small comes from req-03 and req-09 (rank 3, not misses). Its lead over MiniLM is large. Its lead over BGE-small is about 1.3 queries' worth.
- **BGE-small** improves on MiniLM by +0.105 weighted and is a close second.
- **UniXcoder** is no better than MiniLM (0.545 vs 0.555 is noise) at about 20x the Phase A cost. A plausible reason, which is not proven, is that it was not trained for text-to-code retrieval. Code-specialised does not always win.
- **GraphCodeBERT** scored 0. Its embeddings were tightly clustered (mean pairwise cosine 0.779, minimum 0.540 over 300 chunks), and the top results for req-04 were generic import blocks (hubness). This result applies to the **CLS-pooling, no-fine-tuning configuration** only. It does not show that GraphCodeBERT cannot retrieve code.
- **fl-02 is missed by every model.** The question is "Where is the matched view function actually called with the URL arguments?". The gold function is `Flask.dispatch_request` (`app.py:993-1021`). Tests and `View.dispatch_request` match the question's words, so this is a vocabulary trap. The question was not edited after seeing results. It is reported as a hard shared failure.

### 4.3 Phase C: downstream answer quality

| Model | Mean score (n=20) | Gold in top 5: mean (n) | Gold missed: mean (n) | Grounded rate |
|---|---|---|---|---|
| MiniLM | 4.10 | 4.92 (13) | 2.57 (7) | 0.65 |
| BGE-small | 4.40 | 4.93 (15) | 2.80 (5) | 0.55 |
| Jina-code | 4.60 | 4.74 (19) | 2.00 (1) | 0.70 |

Score distribution (count of answers scoring 1 / 2 / 3 / 4 / 5): MiniLM 3 / 0 / 2 / 2 / 13, BGE-small 1 / 0 / 3 / 2 / 14, Jina-code 0 / 1 / 0 / 5 / 14.

Findings:

- **The gaps are small.** One query moving by 4 points shifts a mean by 0.2. The differences of 0.3 and 0.5 are within a couple of queries' worth of noise.
- **Retrieval is what separates the models.** When the gold function was retrieved, all three score about the same (4.74-4.93). MiniLM missed the gold function in 7 queries, BGE-small in 5, Jina in 1. The downstream result mostly restates the Phase B recall result.
- **Jina's slightly lower mean when gold is retrieved** (4.74 vs 4.92-4.93) comes from five answers scored 4 (req-01, req-02, req-07, fl-06, fl-07). All five had the gold function in the top 5, and the other 14 scored 5. This looks like judge granularity, not a real quality difference.
- **Training-data compression is visible but partial.** A few answers scored well even though the gold function was not retrieved (MiniLM req-02: 5, MiniLM req-06: 4, BGE-small req-04: 4). These are cases where the LLM's prior knowledge of `requests` probably helped.
- **The `grounded` rate is noisy.** BGE-small has the lowest rate despite better retrieval than MiniLM. It is reported as a side column and should not be used to rank models.
- **Jina fl-02 scored 2, MiniLM and BGE-small scored 1**, although all three missed the gold function. This shows about one point of judge noise on hard misses.
- **App finding (not an embedding result):** the LLM often cites in its own `【4†src/...】` style instead of the `path:START-END` format the application expects.

### 4.4 Judge spot-check

Six answers were scored blind (model name, judge score and `gold_in_top5` hidden, order shuffled) by a team member who was not the ground-truth reviewer, using the same rubric. The scorer reported using no AI tool and no outside source (self-reported, not verifiable).

| Case | Run | Gold in top 5 | Judge | Scorer | Judge grounded | Scorer: supported |
|---|---|---|---|---|---|---|
| A | Jina req-07 | yes | 4 | 4 | True | no |
| B | MiniLM req-02 | no | 5 | 4 | False | no |
| C | MiniLM fl-08 | no | 1 | 2 | False | no |
| D | BGE-small req-04 | no | 4 | 4 | False | no |
| E | Jina fl-02 | no | 2 | 2 | False | no |
| F | BGE-small req-05 | no | 3 | 3 | False | yes |

- **Score agreement:** 4 of 6 exact, 6 of 6 within one point. The scorer's three stated doubts (A, D, F) were all on rubric boundaries and stay within one point of the judge.
- **Grounded agreement:** 4 of 6, all on "not grounded". The two never agreed on a "yes" (A, F).
- **B:** the gold function was not retrieved, only a test that calls it. The answer still named the right function, headers and method change from the model's memory. The judge gave 5, the scorer 4, and both marked it unsupported.
- **D:** the gold chunk was missed, but a retrieved call site let the model name the right function. `gold_in_top5` is therefore a strict measure.
- **C and E:** confident wrong answers, scored 1-2 by both. The low scores on retrieval failures are fair.
- **Limitations:** n=6, a targeted sample (5 gold-missed cases, 1 gold-retrieved), one scorer who saw the same rubric and gold source as the judge. This checks suspicious cases and does not estimate overall judge accuracy. In particular, the high scores that dominate the means (answers scored 5 with the gold function retrieved) were checked only once.

### 4.5 Robustness check under the shipped chunker

After this evaluation, the team's default chunker became `greedy_sibling_merge` (Muqnit's chunker evaluation, 20 Flask queries, `backend/evaluation/results/chunker_eval.json`). It produces 719 chunks for `requests` and 1017 for `flask`, against 1649 and 2529 for `function_level`. MiniLM and BGE-small were re-run on the same 20 queries, with the same 256-token budget and embedded text. Jina-code, UniXcoder and GraphCodeBERT were not re-run, and Phase C was not repeated.

| Model | R@1 | R@5 | R@10 | P@5 | MRR | Weighted |
|---|---|---|---|---|---|---|
| MiniLM | 0.40 | 0.75 | 0.80 | 0.25 | 0.521 | 0.585 |
| BGE-small | 0.45 | 0.75 | 0.85 | 0.24 | 0.613 | 0.620 |

- BGE-small keeps a higher weighted score, but the lead narrows from +0.105 to +0.035, about one to two queries' worth. R@5 is tied and P@5 is 0.01 lower. Under this chunker the two models are hard to tell apart on 20 queries.
- MiniLM improved (0.555 to 0.585) and BGE-small decreased (0.660 to 0.620) compared with `function_level`.
- Absolute scores are not comparable across chunkers, because fewer and larger chunks make an overlap hit easier.
- The wall-clock time for embedding both repos in this run (about 4.3 min for MiniLM and 14.9 min for BGE-small) is not a latency measurement, because the laptop slowed down partway through. Use the controlled result in Section 4.1 (1.97x). Embedding both repos took about 4.3 min (MiniLM) and about 14.9 min (BGE-small), roughly 3.5x. The run slowed down partway through, so this is not a controlled measurement. It differs from the roughly 2x seen with `function_level`.

---

## 5. Selection against the win condition

| Rule | MiniLM | BGE-small | Jina-code | UniXcoder | GraphCodeBERT |
|---|---|---|---|---|---|
| 1. Weighted > MiniLM (0.555) | n/a | Pass (0.660) | Pass (0.725) | Fail (0.545) | Fail (0) |
| 2. R@5 down at most 2 points | n/a | Pass (+10 pts) | Pass (+30 pts) | Pass (+5 pts) | Fail (-65 pts) |
| 3. P@5 down at most 5 points | n/a | Pass (+11 pts) | Pass (+23 pts) | Pass (+10 pts) | Fail (-22 pts) |
| 4. Latency at most 3x MiniLM | n/a | **Fail** (4.5x in Phase A; about 2x to 3.5x on the real workload (uncontrolled) and **Pass** in the controlled measurement on the shipped workload (1.97x), indicative) | **Fail** (10.4x; not timed in Phase B) | Fail (19.9x; about 7x on the 256-token workload) | Fail (27.4x; about 26x on the 256-token workload) |
| 5. Peak RSS at most 2 GB | Pass (702 MB) | Pass (925 MB) | Pass, tight margin (1799 MB) | Pass (1045 MB) | Pass (1317 MB) |
| 6. Query embed under 500 ms | Pass (17 ms) | Pass (63 ms) | Not measured (needs a persistent worker) | Pass (94 ms) | Pass (108 ms) |
| 7. Downstream at least MiniLM (4.10) | n/a | Pass (4.40) | Pass (4.60) | Not run | Not run |

**Result:** no model satisfies every rule.

- Jina-code and BGE-small satisfy every retrieval and downstream rule. Both fail the latency rule as measured in Phase A.
- UniXcoder and GraphCodeBERT fail on retrieval as well.
- Rule 6 passed for every model that could be measured. It cannot be confirmed for Jina-code until a persistent worker exists, and it must be measured for the finalist before integration.
- BGE-small satisfies every rule if latency is judged on the shipped workload (1.97x, controlled). By the Phase A definition it fails rule 4. Which measurement applies is a team decision.

---

## 6. Limitations

- **Small query set.** 20 queries means one query is 5 points of recall. Differences of a few points, including Jina vs BGE-small, are within the noise.
- **Label provenance.** Labels were drafted by an LLM, reviewed by a second person and spot-checked by the author on four queries.
- **Chunker and budget.** Phase B and Phase C use the `function_level` chunker at a fixed 256-token budget (MiniLM's limit), chosen at that time by manual inspection. The team later chose `greedy_sibling_merge` from its own evaluation, and it is now the shipped default. Section 4.5 re-checks MiniLM and BGE-small under it. The 256 budget favours MiniLM and restricts BGE-small (512) and Jina. About a third of `function_level` chunks are `fragment` (`#partN`), and the corpus includes test files. All of this is the same for every model.
- **Earlier numbers.** An earlier 25% R@1 figure from the team's harness is not comparable (whole-file gold labels, different chunker and text).
- **Phase A latency basis.** It used old 2048-character chunks and 100 chunks from one repository, and the models truncate at different lengths. A controlled measurement on the shipped chunker (Section 4.1) was added for MiniLM and BGE-small only. Jina-code, UniXcoder and GraphCodeBERT have only the Phase A figure and the uncontrolled Phase B wall-clock times.
- **Phase C.** The judge and the answerer are the same model. The expected answer is source code, and the judge prompt is ours. The numbers are not comparable to the R&D report's 3.95. `requests` and `flask` are probably in the LLM's training data, which dilutes the retrieval effect.
- **Jina-code operations.** It runs remote code (`trust_remote_code`), so a revision must be pinned before deployment. It needs its own Python 3.11 environment. It needs a persistent worker to serve queries. Its RAM margin below 2 GB is tight.
- **GraphCodeBERT.** The result applies only to CLS pooling with no fine-tuning.
- **Single run.** Phase B and Phase C were run once, with no repeat for variance.

---

## 7. Decision

**Status: open. Pending supervisor/team review.**

The latency rule (at most 3x MiniLM) is part of the agreed win condition and has **not** been relaxed in this document.

Options for review:

| Option | Retrieval | Downstream | Cost and risk |
|---|---|---|---|
| **A. Stay on MiniLM** | Weighted 0.555, R@5 0.65 | 4.10 | No change and no integration work. Misses 7 of 20 gold functions in the top 5. |
| **B. Switch to BGE-small** | Weighted 0.660, R@5 0.75 | 4.40 | Latency 4.5x in Phase A (fails the 3x rule as defined), 1.97x in a controlled measurement on the shipped chunker (passes). 925 MB RSS, 197 ms per query. Drop-in with sentence-transformers. Needs the query-prefix handling already in embedder.py. |
| **C. Switch to Jina-code** | Weighted 0.725, R@5 0.95 | 4.60 | 10.4x latency in Phase A, 1799 MB RSS. Remote code, separate Python 3.11 environment, persistent worker required. |

What the supervisor/team needs to decide:

1. Whether the 3x latency rule applies as written, or whether it should be re-measured on the real 256-token workload for the finalist only.
2. Whether the operational cost of Jina-code (separate venv, persistent worker, pinned remote code) is acceptable for the retrieval gain.
3. Whether a +0.105 weighted gain (BGE-small) justifies a change, given the 20-query noise.

The decision was left open pending review. After discussion the team decided to adopt `BAAI/bge-small-en-v1.5`:

**Decision 

(Decided by Team, [27/11/2026]):** `BAAI/bge-small-en-v1.5` replaces `all-MiniLM-L6-v2`. It improves the weighted retrieval score from 0.555 to 0.660 (R@1 0.40 to 0.55, R@5 0.65 to 0.75, P@5 0.22 to 0.33) and downstream answer score from 4.10 to 4.40, with 925 MB peak memory and a 63 ms query embedding. By the Phase A definition it fails the 3x latency rule (4.5x). A controlled measurement made after the decision, on the chunks the application actually produces, gives 1.97x, which passes (Section 4.1). The team chose BGE-small before that measurement existed, and it does not change the decision. Jina-code retrieved better (0.725) but needs a separate Python 3.11 environment, remote code, a persistent worker and 1.8 GB of RAM, so it was not chosen. The latency rule was not met and was waived by this decision, not relaxed in the evaluation. A robustness run under the shipped greedy_sibling_merge chunker narrowed BGE-small's lead to +0.035 weighted (Section 4.5).

---

## 8. Impact on the codebase (after the decision)

If MiniLM is replaced:

- `pipeline.py`: take the model name as a parameter. Store `embedding_model` and `embedding_dim` in `metadata.json`. Note that the pipeline currently hardcodes the embedding model and derives the chunk budget from the loaded model (`model.tokenizer`, `model.max_seq_length`), so chunking would change per model, and the wrapper in `embedder.py` would need to expose those attributes or the budget would have to be fixed.
- `routers/query.py`: check the query model's dimension against `metadata["embedding_dim"]` and refuse to search on a mismatch. The query path must embed with `encode_queries` so that BGE-small's instruction prefix is applied. Documents are embedded without it.
- Existing indexes would need re-embedding.
- Jina-code only: a persistent worker for query embedding.
- The retrieval work on BM25 plus reciprocal rank fusion (Mu-Rizwan) depends on the chosen model and must be told the result.
- end-to-end check passed on Flask (BGE-small) and openshorts (MiniLM).

---

## 9. Artifacts

| Item | Location |
|---|---|
| Embedder registry and loaders | `backend/indexing/embedder.py`, `backend/indexing/jina_worker.py` |
| Ground truth | `backend/evaluation/ground_truth_spec.json`, `ground_truth.json`, `build_ground_truth.py` |
| Phase A | `backend/evaluation/benchmark_embedding_models.py`, `results/phase_a_isolated.json` |
| Phase B | `backend/evaluation/evaluate_embedding_models.py`, `results/phase_b_retrieval.json`, `results/phase_b_details.csv` |
| Phase C | `backend/evaluation/generate_answers.py`, `judge_answers.py`, `results/phase_c_answers.json`, `phase_c_judged.json`, `phase_c_downstream.json` |
| Judge spot-check | `backend/evaluation/make_spotcheck_sheet.py`, `results/spotcheck/` |

Do not re-run `build_ground_truth.py` against the current chunker. Its signature and chunk types changed, so keep the committed ground-truth file. Delete `data/indexes/_eval_cache/` if the chunker changes.