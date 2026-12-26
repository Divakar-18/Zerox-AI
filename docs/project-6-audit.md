# Zerox Project 6 audit

This checklist audits the RAG implementation and saved measurements at `b4eeb8fce1f142a14cbc671643b86c039c51633d`. The baseline and dataset are preserved. The [public portfolio](https://divakar-ai.vercel.app/projects/zerox) presents a recorded demo replay. The [local Docker app](../README.md#run-locally) runs new queries.

| Phase | Verified requirements and evidence |
| --- | --- |
| 1. Ingestion | Markdown, TXT, HTML and text-based PDF extraction preserve section headings or page numbers. SQLite retains original bytes and normalized sections for re-indexing. Fixed overlap, section-aware recursive and semantic chunking share a corpus revision across Chroma and BM25. Deduplication skips chunks with cosine similarity strictly greater than 0.95 and returns the matching chunk ID. [Loader](../app/documents.py) · [Indexing and re-indexing](../app/rag.py) · [Phase 1 tests](../tests/test_phase1.py) |
| 2. Retrieval | Chroma cosine ranking and BM25 each return up to 10 results. Configurable weighted Reciprocal Rank Fusion defaults to 0.7 dense and 0.3 sparse. A separate question–passage reranker scores up to 20 fused candidates and returns up to five. The saved live Nomic/MiniLM trace shows the dense, sparse, fused and reranked orders for `ERR-CACHE-417`. [Retrieval](../app/rag.py) · [ONNX cross-encoder](../app/reranking.py) · [Phase 2 tests](../tests/test_phase2.py) · [Live trace](phase2-query-trace.json) |
| 3. Answers | Generation uses numbered context blocks. Each claim–citation pair receives a judge ruling and must have a verbatim excerpt in its cited passage. The response includes rejected checks, retrieval, citation coverage, completeness, composite confidence, and structured abstention with findings, missing information and suggested sources. [Answer pipeline](../app/answers.py) · [Phase 3 fixture tests](../tests/test_phase3.py) · [Live deadline, abstention and false-citation evidence](demo/evidence.json) |
| 4. RAG evaluation | The approved dataset has 16 lookups, 12 multi-hop, 12 unanswerable and 12 ambiguous cases. The archive contains correctness, faithfulness, expected-section recall and citation accuracy across 52 cases per strategy, 156 evaluations total and zero recorded correctness-scoring errors. A saved change to `app/rag.py` triggered a completed run on December 23, 2026. Its three metric rows match the archive. The archive's `mode: "pilot"` labels runs that permit unreviewed inputs. [Dataset](../evaluation/ai-source-checked.jsonl) · [Archive](../evaluation/ai-benchmark.json) · [Runner](../scripts/evaluate.py) · [Watcher and reproduction](../README.md#run-the-approved-benchmark-on-changes) |
| 5. Delivery | FastAPI documents `POST /v1/ask`, `GET /v1/documents` and `POST /v1/ingest` in OpenAPI. The React dashboard shows clickable citations, rankings and confidence scores. The published Compose evidence covers a 13-document seed, verified deadline and same-query hybrid versus dense comparison. [API](../app/main.py) · [React dashboard](../frontend/src.jsx) · [Compose](../docker-compose.yml) · [Seed](../scripts/seed_demo.py) · [API/browser smoke test](../scripts/smoke_phase5.py) · [Recorded evidence](demo/evidence.json) |
| 6. Portfolio | The 56-second repository walkthrough shows ingestion, questions of varying difficulty, the same-query retrieval comparison, abstention and rejection of the false 90-minute claim. The case study leads with measured results, lists denominators for all three strategies, and describes the observed hybrid comparison as mixed. [Walkthrough](demo/zerox-demo.webm) · [Timestamps and case study](case-study.md) · [Captioned portfolio replay](https://divakar-ai.vercel.app/projects/zerox) |

## Approved substitutions and recorded configuration

- **Embeddings.** Approved local `ollama:nomic-embed-text` substitute for OpenAI `text-embedding-3-small`.
- **Dataset.** Approved 52 AI-authored, source-checked reference cases substitute for manually authored answers. All 52 human-review flags remain pending.
- **Measured inference.** Both runs used Qwen 2.5 0.5B for generation and the quantized MiniLM-L6-v2 ONNX cross-encoder. The demo used Qwen 2.5 3B for citation and completeness checks. The benchmark used Qwen 2.5 0.5B for those live checks and Qwen 2.5 3B as its independent evaluation judge. The generation route differs from the brief's GPT-4o or Claude Sonnet examples. Default Compose uses an Ollama reranker. [Exact demo settings](../docker-compose.minilm.yml) · [Benchmark launcher](../scripts/phase4-local.ps1)

The saved benchmark ranks semantic chunking highest on faithfulness at **61.11%** (11/18 answered cases with partial credit) and citation accuracy at **72.22%** (26/36 published claim–citation pairs). Fixed overlap led on answer correctness at **33.65%** (17.5/52). All three strategies tied at **97.50%** expected-section recall (39/40 equivalent case scores). [All four metrics by strategy](case-study.md)

## Docker comparison timeout follow-up

The earlier `c5dc96e` browser smoke recorded HTTP 502 on `POST /v1/ask/compare`. Ollama logged 197 seconds for the draft and a failed 300-second chat call during citation verification. That run used a Windows bind mount for the Ollama model cache. After restarting Docker, a fresh seeded run with the same bind mount took 184.30 seconds and returned HTTP 200, so the 502 did not recur every time. In that trace, the first citation check took 112.05 seconds, including 65.87 seconds loading Qwen 3B. The other citation check took 11.70 seconds with the judge already resident. Ollama reported 23.85 seconds of model load during the draft. Embedding and reranking took less than a second combined.

Copying the same weights into Docker's Linux `ollama-data` named volume reduced the first Qwen 3B load from 65.87 to 53.71 seconds. The native-volume request still took 199.53 seconds and returned HTTP 200. The storage change alone therefore did not resolve the latency. A smaller trial with Qwen 2.5 0.5B as the judge returned `supported: true` with an empty quote for both the correct 15-minute claim and the false 90-minute claim. The exact-quote check rejected both rulings, so this model was dropped as a candidate for the profile.

The cache tests used Ollama 0.13.5, `nomic-embed-text`, Qwen 2.5 0.5B for generation, and Qwen 2.5 3B for citations and completeness. The low-memory profile shares Qwen 2.5 1.5B across all three chat roles so the first citation no longer loads a second Qwen model. All tests used the pinned MiniLM ONNX reranker, temperature 0, a 4096-token chat context, and a 384-token chat output cap. Ollama kept one model resident and processed one request at a time. The provider timeout stayed at 300 seconds. The original benchmark remains the evidence for its recorded model configuration.

The timing probe wrapped the API's embedding, reranking and model calls and read Ollama's per-call load counter. Times below are seconds. Browser totals include retrieval and UI request overhead. Citation time sums both claim checks. The first query in each run started after seeding 13 documents.

| Setup | HTTP | Embedding | Rerank | Draft | Citations | Completeness | Browser total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Windows bind mount, separate chat models | 200 | 0.46 | 0.30 | 32.40 | 123.74 | 26.66 | 184.30 |
| Native volume, separate chat models | 200 | 0.29 | 0.47 | 28.67 | 127.64 | 40.30 | 199.53 |
| Native volume, shared 1.5B before numeric check, first | 200 | 0.12 | 0.33 | 54.31 | 30.89 | 8.68 | 95.30 |
| Native volume, shared 1.5B before numeric check, repeat | 200 | 3.98 | 0.42 | 72.64 | 53.66 | 15.33 | 147.01 |
| Low-memory profile with numeric check, first | 200 | 0.37 | 0.20 | 43.24 | 34.09 | 8.21 | 92.57 |
| Low-memory profile with numeric check, repeat | 200 | 4.23 | 0.32 | 56.43 | 23.16 | 7.36 | 95.36 |

With the numeric check enabled, the first citation spent 0.43 seconds on model loading, down from 65.87 seconds in the bind-mounted baseline. Ollama reported one resident chat model using 1.1 GB. Both ranking modes kept the same order. Scores below are cross-encoder relevance for hybrid and cosine similarity for dense only.

| Rank | Hybrid | Dense only |
| ---: | --- | --- |
| 1 | `incident-runbook.md`, P1 customer update (0.999661) | `incident-runbook.md`, P1 customer update (0.832287) |
| 2 | `incident-runbook.md`, Ownership (0.000243) | `L-oncall.txt` (0.660533) |
| 3 | `L-oncall.txt` (0.000084) | `I-credentials.txt` (0.643253) |
| 4 | `I-credentials.txt` (0.000025) | `F-deployment.txt` (0.617947) |
| 5 | `J-scheduled-jobs.txt` (0.000018) | `J-scheduled-jobs.txt` (0.609712) |

Before the numeric check, the 1.5B judge marked the false 90-minute deadline supported while returning the actual 15-minute passage. The low-memory profile now checks that each explicit numeric literal in a claim appears in its verbatim quote. This is a conservative consistency check that can reject spelled-out numbers or unit conversions. It complements the judge's entailment decision. The original Compose profile leaves the additional check disabled. All 24 repository tests passed, including matching numbers, mismatched numbers, and the default setting.

On both final dashboard requests, clicking citation [1] opened the exact runbook sentence, “During a P1 incident, send the first customer status update within 15 minutes of declaration.” The two ranking payloads matched the baseline, including scores. The live verifier accepted the 15-minute control and rejected the false 90-minute control with no supporting quote. The 1.5B model also added a background sentence and scored completeness 0 on this answered lookup, compared with 1 in the 3B-judge baseline. These checks cover this dashboard query and the two citation controls. [Profile and smoke-test instructions](../README.md#low-memory-dashboard-profile)
