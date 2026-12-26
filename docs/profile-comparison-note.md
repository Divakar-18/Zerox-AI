# Zerox low-memory profile decision

**Keep the fast profile opt-in.** Sharing Qwen 2.5 1.5B for drafting and verification reduced latency in the live P1 lookup. In the 52-case comparison, it answered more often and received lower automated correctness and citation scores. [Low-memory setup](../README.md#low-memory-dashboard-profile)

## Observed timings

The live dashboard tested one P1 deadline query with Docker's native model volume. Baseline returned HTTP 200 in **199.53 s**. Fast returned HTTP 200 in **92.57 s** on the first query and **95.36 s** on the repeat. Grouped evaluation medians across all 52 cases were **28.72 s baseline** and **37.10 s fast**. Grouped times sum retrieval, drafting, and verification in batches and exclude interactive model swapping. [Live dashboard audit](project-6-audit.md#docker-comparison-timeout-follow-up)

## Recorded judge scores and evidence review

The profiles used the same retrieval snapshot and 52 AI-authored, source-checked cases. Separate Qwen 3B scoring calls produced these results. Correctness includes partial credit.

| Profile | Correctness | Supported citation pairs | Answered |
| --- | ---: | ---: | ---: |
| Baseline | 30.39% (15.5/51) | 100.00% (34/34) | 19/52 |
| Fast | 26.47% (13.5/51) | 51.58% (49/95) | 31/52 |

Of the 13 fast-only answers, the judge graded one fully correct. Evidence review found nine supplied every requested reference fact, with citation quality assessed separately. Three had confirmed unsupported citations (`seed-06`, `seed-07`, `seed-14`). `seed-35` should have abstained because the corpus gives no numerical shard ceiling. `seed-42` and `seed-45` needed clarification.

The judge originally rejected all 12 disputed citation pairs. Evidence review found six supported and left six unresolved because of incomplete claims or missing conditions. Two additional negative checks were corrected in the fast-only review. Both saved `seed-46` grades are null after a judge extraction error. The evidence review records 0/2 for each because neither response asked the required clarifying question. Raw judge messages came from targeted replays. These findings are separate from the recorded automated scores.
