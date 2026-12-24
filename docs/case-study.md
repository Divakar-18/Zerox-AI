# Zerox case study

Zerox answers questions over internal documents and lets a reviewer inspect the evidence for each response. The public demo uses a 13-document sample corpus containing an incident runbook and synthetic cache operations notes.

```mermaid
flowchart LR
  A[Upload Markdown, text, HTML, or PDF] --> B[Normalize and chunk]
  B --> C[Chroma cosine index]
  B --> D[BM25 index]
  C --> E[Weighted rank fusion]
  D --> E
  E --> F[Relevance reranker]
  F --> G[Draft from numbered chunks]
  G --> H[Verify claim and exact source quote]
  H --> I[Answer with clickable citations]
  H --> J[Abstain when evidence is insufficient]
```

Chroma handles semantic matching, while BM25 provides a separate ranking for exact identifiers such as `ERR-CACHE-417`. Reciprocal rank fusion combines those rankings before the reranker selects five chunks. The dashboard shows the hybrid shortlist beside a five-result cosine-only baseline for the same question. The answer uses the hybrid shortlist.

## Measured evaluation

The approved dataset contains 52 AI-authored, source-checked cases. It includes 16 lookups, 12 multi-hop cases, 12 unanswerable questions, and 12 ambiguous questions. It has zero human-reviewed cases. The same 13 documents, questions, and model settings were used for each strategy. A save-triggered replay reproduced the benchmark, with 156 evaluations and zero recorded scoring errors.

| Chunking | Correctness | Faithfulness | Expected-section recall | Citation accuracy |
| --- | ---: | ---: | ---: | ---: |
| Fixed overlap | 33.65% (17.5/52) | 57.14% (12/21) | 97.50% (39/40) | 38.89% (14/36) |
| Section-aware recursive | 32.69% (17/52) | 55.56% (10/18) | 97.50% (39/40) | 41.38% (12/29) |
| Semantic | 27.88% (14.5/52) | 61.11% (11/18) | 97.50% (39/40) | 72.22% (26/36) |

Correctness and faithfulness allow partial credit. Faithfulness covers answered questions. Section recall measures the expected anchors covered by the retrieved shortlist and excludes cases without anchors. Citation accuracy measures the fraction of published claim?citation pairs supported by the cited chunks.

Semantic chunking produced the highest faithfulness and citation accuracy in this run. Fixed overlap gave the highest correctness. All three retrieved the same share of expected sections. The gap between section recall and correctness shows that retrieving useful material did not consistently lead to a complete, correct answer. [Benchmark and per-case results](../evaluation/ai-benchmark.json) ? [Source-checked dataset](../evaluation/ai-source-checked.jsonl)

## Demo environment

The API, ChromaDB, Ollama, and React dashboard ran under an isolated Docker Compose project. Two seed passes kept the corpus at 13 documents and 14 chunks. The live browser smoke test verified the two rankings, all four displayed confidence scores, and an inline citation opening the exact passage for the 15-minute P1 deadline.

The smoke run used Nomic embeddings, MiniLM reranking, Qwen 2.5 0.5B generation, and Qwen 2.5 3B citation verification. This differs from the benchmark citation-verifier setting. CPU inference with one resident model can take several minutes. The demo omits model wait time.

To reproduce those model routes, set `ANSWER_MODEL=ollama:qwen2.5:0.5b`, `CITATION_JUDGE_MODEL=ollama:qwen2.5:3b`, and `EMBEDDING_MODEL=ollama:nomic-embed-text`. Mount the MiniLM ONNX model and tokenizer directory into the API container and set its `RERANK_MODEL` to `cross-encoder:<mounted-directory>`. The verified run used `OLLAMA_NUM_CTX=4096` and `OLLAMA_NUM_PREDICT=384`.

## What the live comparison showed

The deadline question placed the correct runbook section first in both retrieval lists. Hybrid placed the runbook's Ownership section second, although its dense rank was eighth. Dense-only returned the deployment note in fourth place. The verification step rejected the draft citation to Ownership because that passage contains no deadline and kept the citation from the timing section. This query shows that fusion changes the evidence shortlist. Both approaches retrieved the section needed to answer it.

On the multi-part cache question, both rankings contained the error catalog and recovery note. Hybrid placed the recovery note second, one position higher than dense-only. The answer cited the rollback value of 300 but omitted the queue, even though the catalog contained it. The completeness judge also flagged the rollback part as unresolved despite the answer stating the value. The Paris staffing question ended in an explicit abstention.

[Short demo recording](demo/zerox-demo.webm) · [Observed API responses and rankings](demo/evidence.json)
