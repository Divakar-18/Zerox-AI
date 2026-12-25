# Zerox case study

On the 13-document demo corpus, **semantic chunking recorded 61.11% faithfulness (11/18) and 72.22% citation accuracy (26/36)**, the highest of the three strategies. Fixed overlap scored highest on answer correctness at 33.65%. All three strategies tied on expected-section recall at 97.50%.

The approved benchmark used 52 AI-authored, source-checked questions in place of a handwritten dataset. It covers 16 lookups, 12 multi-hop questions, 12 unanswerable questions, and 12 ambiguous questions. All 52 retain pending human-review status. The corpus is one sample incident runbook and 12 synthetic operations notes. Each strategy used the same questions, corpus, and model settings. The save-triggered run reproduced all 156 evaluations with zero recorded scoring errors. [Benchmark and per-case results](../evaluation/ai-benchmark.json) | [Reference dataset](../evaluation/ai-source-checked.jsonl)

The archive's `mode: "pilot"` records the runner's `--pilot` flag, which permits unreviewed inputs. The archive contains the complete approved AI-authored benchmark, with 52 cases in each strategy. [Reproduction settings](../README.md#run-the-approved-benchmark-on-changes)

| Chunking | Correctness | Faithfulness | Expected-section recall | Citation accuracy |
| --- | ---: | ---: | ---: | ---: |
| Fixed overlap | 33.65% (17.5/52) | 57.14% (12/21) | 97.50% (39/40) | 38.89% (14/36) |
| Section-aware recursive | 32.69% (17/52) | 55.56% (10/18) | 97.50% (39/40) | 41.38% (12/29) |
| Semantic | 27.88% (14.5/52) | 61.11% (11/18) | 97.50% (39/40) | 72.22% (26/36) |

Correctness compares the answer with the reference. Faithfulness judges support from the retrieved passages and includes answered cases only. Both scores allow partial credit. Expected-section recall averages the share of expected section anchors retrieved on the 40 cases with anchors.

Citation accuracy rechecks each distinct claim and numeric citation label in the final answer against the exact retrieved chunk referenced by that label. One claim with two cited chunks can contribute two pairs. The denominator covers published pairs after the live citation filter. It excludes rejected drafts and abstentions with no citations. The metric measures support for published references. Citation coverage in the dashboard instead measures how many drafted claims received at least one verified citation.

## What the live comparison showed

The dashboard compares hybrid and dense-only rankings for the same question and generates its answer from the hybrid shortlist. The two observed comparisons were mixed:

- For the P1 deadline, both lists ranked the correct runbook section first. Hybrid ranked the Ownership section second, up from eighth in the full dense ranking. Ownership contains no deadline. The verifier rejected the draft citation to that section and kept the verified timing citation.
- For the cache rollback-and-routing question, both lists contained the error catalog and recovery note. Hybrid moved the recovery note from third to second. The answer cited the rollback value of 300 and omitted the queue even though it had retrieved the catalog. The completeness judge also marked the rollback part unresolved despite the stated value.
- For a question about overnight reception staffing in Paris, the API abstained. In a separate live negative control, the citation verifier rejected a 90-minute deadline claim against the 15-minute runbook passage and returned no supporting quote.

These examples show that hybrid retrieval changes the evidence available to the generator. They do not establish a general advantage over dense-only retrieval. [Live responses, rankings, and citation control](demo/evidence.json)

## Implementation and model routes

The pipeline normalizes and chunks documents, builds a Chroma cosine index and a `rank_bm25` BM25Plus index, combines ranks with weighted reciprocal rank fusion, and reranks the resulting candidates. The answer generator uses the selected passages. The citation verifier checks each claim against its cited passage and requires an exact supporting excerpt.

The brief names OpenAI `text-embedding-3-small` and GPT-4o or Claude Sonnet. The measured demo and benchmark used the approved Nomic embeddings substitute. The recorded generation and verification routes used local Qwen to run without paid credentials. The application also supports the OpenAI embedding route and OpenAI or Anthropic generation.

| Role | Verified Compose demo | Phase 4 benchmark |
| --- | --- | --- |
| Embeddings | `ollama:nomic-embed-text` | Same |
| Answer generation | `ollama:qwen2.5:0.5b` | Same |
| Reranking | MiniLM-L6-v2 ONNX cross-encoder | Same model |
| Citation and completeness during generation | `ollama:qwen2.5:3b` | `ollama:qwen2.5:0.5b` |
| Independent evaluation judge | Not part of the demo request path | `ollama:qwen2.5:3b` |

The Compose demo used `OLLAMA_NUM_CTX=4096`, `OLLAMA_NUM_PREDICT=384`, and one resident model. Two seed passes kept the corpus at 13 documents and 14 chunks. The edited demo uses captures from the live Docker Compose run and omits inference wait time. [Demo recording](demo/zerox-demo.webm) | [Setup instructions](../README.md#run-locally)

| Time | Scene |
| --- | --- |
| 00:07 | Runbook upload and indexed-chunk confirmation |
| 00:14 | Straightforward P1 deadline lookup |
| 00:21 | Hybrid and dense-only rankings for that lookup, with the clicked citation |
| 00:28 | Multi-part cache question |
| 00:35 | Abstention on a question outside the corpus |
| 00:42 | Rejected draft citation to the Ownership section |
| 00:49 | Rejected false 90-minute deadline claim |
