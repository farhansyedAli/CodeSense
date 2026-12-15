# Phase C judge spot-check

Sample: 6 answers, targeted (not random): 5 with gold missed from the top 5, 1 with gold retrieved. Scored blind (model name, judge score and gold_in_top5 hidden, order shuffled) by a team member who was not the ground-truth reviewer using the Section 3.4 rubric. He reported using no AI tool and no outside source.

| Case | Run | Gold in top 5 | Judge | Junior | Judge grounded | Junior supported |
|---|---|---|---|---|---|---|
| A | Jina req-07 | yes | 4 | 4 | True | no |
| B | MiniLM req-02 | no | 5 | 4 | False | no |
| C | MiniLM fl-08 | no | 1 | 2 | False | no |
| D | BGE-small req-04 | no | 4 | 4 | False | no |
| E | Jina fl-02 | no | 2 | 2 | False | no |
| F | BGE-small req-05 | no | 3 | 3 | False | yes |

Score agreement: 4/6 exact, 6/6 within one point. Junior's doubts (A 3 vs 4, D 3 vs 4, F 2 vs 3) were all rubric-boundary cases and stay within one point of the judge.
Grounded flag agreement: 4/6, all on "not grounded"; the two never agreed on a "yes" (A, F).

Findings:
- No disagreement larger than one point; one judge-high (B) and one judge-low (C) case, so no direction can be inferred from n=6.
- B: a gold-missed answer scored 5 (judge) and 4 (junior); the correct content came from the model's knowledge of requests, not the snippets.
- D: gold chunk missed, but the retrieved call site let the model name the right function; gold_in_top5 is a strict measure.
- The grounded flag is unreliable at claim level; reported as a side column only.

Limitations: n=6, targeted sample, one scorer, junior saw the same rubric and gold source as the judge, scorer was a different person from the ground-truth reviewer (independent of the labels). This checks suspicious cases and does not estimate overall judge accuracy.