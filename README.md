# Zerox

```mermaid
flowchart LR
    Input["LLM output + optional prompt"] --> Fact["Factuality critic"]
    Input --> Logic["Logic critic"]
    Input --> Complete["Completeness critic"]
    Fact --> Judge["Adjudicator"]
    Logic --> Judge
    Complete --> Judge
    Judge --> Verdict["Verdict in SQLite"]
    Verdict --> Analytics["Critic analytics"]
```

Zerox ingests documents, combines semantic and keyword search, and answers questions with citations to verified excerpts. Its separate arbitration workflow lets three specialist critics independently evaluate an LLM output before an adjudicator resolves their findings.

[Try the portfolio replay](https://divakar-ai.vercel.app/projects/zerox) · [Watch the Docker Compose demo](docs/demo/zerox-demo.webm) · [Read the case study](docs/case-study.md) · [Project 6 evidence checklist](docs/project-6-audit.md)

![Zerox dashboard showing the verified P1 deadline and the two retrieval rankings](docs/demo/dashboard.png)

## Run locally

```sh
git clone https://github.com/Divakar-18/Zerox-AI.git
cd Zerox-AI
docker info
docker compose up -d --build --wait
docker compose run --no-deps --rm seed
```

Open the [dashboard](http://127.0.0.1:8080), [Swagger UI](http://127.0.0.1:8000/docs), or [OpenAPI document](http://127.0.0.1:8000/openapi.json). Compose serves the API and dashboard on loopback and runs Chroma and local Ollama on the private Compose network. LangGraph runs inside the API process. SQLite uses the `app-data` volume, Chroma uses `chroma-data`, and Ollama uses `ollama-data`. [Docker Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/)

The bundled configuration uses Qwen for factuality and adjudication, Llama for logic, and Gemma for completeness. Compose defaults to Nomic embeddings and Qwen for answers. Outside Compose, the application defaults to OpenAI `text-embedding-3-small` for embeddings and GPT-4o for answers. Copy [.env.example](.env.example) to `.env` to enable OpenAI or Anthropic for individual roles. Model routes use the format `provider:model`. [OpenAI embeddings](https://developers.openai.com/api/reference/resources/embeddings/methods/create) · [Ollama embeddings](https://docs.ollama.com/capabilities/embeddings)

Default Compose uses `ollama:qwen2.5:3b` for reranking. To use the measured demo's RAG configuration, [download the pinned MiniLM files](#download-the-measured-minilm-reranker) and start Compose with the opt-in override:

```sh
docker compose -f docker-compose.yml -f docker-compose.minilm.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.minilm.yml up -d --build --wait
docker compose -f docker-compose.yml -f docker-compose.minilm.yml run --no-deps --rm seed
```

The override mounts the MiniLM files read-only at `/models/minilm` and uses Nomic embeddings, Qwen 2.5 0.5B for generation, and Qwen 2.5 3B for citation and completeness checks. It uses a context window of 4096, up to 384 output tokens, one Ollama request at a time, and one resident model. [Measured demo and benchmark settings](docs/case-study.md#implementation-and-model-routes)

### Low-memory dashboard profile

This opt-in profile uses Qwen 2.5 1.5B for generation, citation verification, and completeness. Sharing one chat model removes the model swap between drafting and verification. Ollama still runs one request at a time with one model resident. The first start downloads the chat model (about 1 GB). Keep model weights in Docker's native `ollama-data` volume on Windows. [Comparison timeout audit](docs/project-6-audit.md#docker-comparison-timeout-follow-up)

The profile requires explicit numerals in a claim to appear in its verbatim supporting excerpt. This can reject a valid citation when the source writes a number out or uses a different unit.

```sh
docker compose -f docker-compose.yml -f docker-compose.minilm.yml -f docker-compose.low-memory.yml up -d --build --wait
docker compose -f docker-compose.yml -f docker-compose.minilm.yml -f docker-compose.low-memory.yml run --no-deps --rm seed
```

For local development with Python 3.11+:

```sh
python -m pip install -r requirements.txt
python -m uvicorn app.main:app
```

Set `FIXTURE_MODE=1` in the environment to exercise the bundled cases with scripted critic and adjudicator responses and deterministic token-vector embeddings. Use a separate `DATA_DIR` per embedding model. Set `API_TOKEN` to require `Authorization: Bearer <token>` on the data routes. Prompts, responses, raw documents and extracted text persist in the local data directory. Cloud model routes send inputs to the configured provider. The Dockerfile uses one worker because the embedded Chroma index and BM25 snapshot are managed by a single API process.

## API

| Method | Endpoint | Result |
| --- | --- | --- |
| POST | `/v1/arbitrate` | Submit `output`, optional `prompt`, and optional `compare_baseline` |
| POST | `/v1/arbitrate/batch` | Submit `{"items": [...]}` for up to 20 evaluations, with an ordered result or error for each item |
| GET | `/v1/arbitrations/{id}` | Retrieve the input, all critic findings, model identifiers and the full adjudication |
| GET | `/v1/analytics` | Return counts, agreement rates, baseline comparison and tied leaders |
| GET | `/v1/documents` | List document IDs, filenames and indexed chunk counts |
| POST | `/v1/ingest` | Upload Markdown, plain text, HTML or text-based PDF as multipart `file` |
| POST | `/v1/documents/{document_id}/reindex` | Replace a stored document's chunks using new settings |
| POST | `/v1/search` | Return reranked chunks with corpus metadata, dense and sparse ranks, and both scores |
| POST | `/v1/ask` | Return a grounded answer, claim-level citation checks, confidence and evidence gaps |
| POST | `/v1/ask/compare` | Return the hybrid answer and compare hybrid and dense-only rankings |
| GET | `/health` | Report API startup and configured mode |

A verdict is `fail` if any critical finding is upheld, `revise` if any other finding is upheld, and `pass` if the adjudicator upholds zero findings. The adjudicator returns an upheld or overruled decision with a reason for every proposed finding. Failed provider calls or invalid adjudications surface as errors. [LangGraph fan-in semantics](https://reference.langchain.com/python/langgraph/graph/state/StateGraph/add_edge)

## Hybrid retrieval

```mermaid
flowchart LR
    Docs["Internal documents"] --> Chunks["Normalize and chunk"]
    Chunks --> Dense["Chroma / dense vectors"]
    Chunks --> Sparse["BM25 / keywords"]
    Dense --> Fusion["Reciprocal rank fusion"]
    Sparse --> Fusion
    Fusion --> Rerank["Relevance reranking"]
    Rerank --> Answer["Answer with verified citations"]
```

```sh
curl -F "file=@examples/incident-runbook.md" -F "strategy=recursive" http://127.0.0.1:8000/v1/ingest
curl -H "Content-Type: application/json" -d '{"question":"When is the first P1 customer update due?"}' http://127.0.0.1:8000/v1/ask
```

On Windows PowerShell, use `curl.exe` in place of `curl` or submit the same requests through Swagger UI.

| Strategy | Boundary |
| --- | --- |
| `fixed` | Character windows with configurable overlap within each section or page |
| `recursive` | LangChain separators preserve paragraph and line boundaries where possible, with configurable overlap |
| `semantic` | Consecutive sentence embeddings determine topic boundaries, with a maximum chunk size. The similarity threshold is configurable |

The loader preserves original uploads and normalized sections or PDF pages. Ingestion skips chunks with cosine similarity greater than 0.95 against the active corpus or chunks already accepted in the same upload. The response records each skipped chunk and the matching chunk ID. Re-indexing replaces a document's active chunks in one SQLite transaction.

Chroma indexes vectors by cosine distance. BM25 indexes the same chunk IDs and can match exact runbook terms and identifiers. Search builds both indexes from one committed corpus revision before serving it, using reciprocal rank fusion to combine their rankings. The Chroma index is cached on disk and can be rebuilt from SQLite. This single-node design rebuilds indexes after changes and uses an exact cosine scan for deduplication. [Chroma HNSW configuration](https://cookbook.chromadb.dev/core/configuration/)

Dense retrieval returns up to 10 cosine-ranked chunks. BM25 returns up to 10 keyword-ranked chunks. Weighted reciprocal rank fusion adds each list's `weight / (60 + rank)` using one-based ranks. Set `RRF_DENSE_WEIGHT` and `RRF_SPARSE_WEIGHT` to tune the defaults of 0.7 and 0.3. An LLM judge scores the top 20 fused candidates, including every candidate when the union is smaller. Search returns up to five hits with their fusion and rerank scores. A smaller `top_k` only reduces the final output size.

Set `RERANK_MODEL` to an Ollama, OpenAI, or Anthropic route. Compose defaults to `ollama:qwen2.5:3b`. Outside Compose the default is the configured answer model. Fixture mode uses deterministic keyword coverage for its rerank scores.

For CPU cross-encoder reranking, put MiniLM's `tokenizer.json` and a compatible ONNX export in the same directory, naming the export `model.onnx`. Set `RERANK_MODEL=cross-encoder:<directory>`. With Compose, use a directory inside the mounted data volume. [MiniLM model files](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/tree/739bce82df32cacea8ff0edf73ab49ae315e5a5f)

### Download the measured MiniLM reranker

Run from the repository root. The demo and benchmark used the quantized AVX2 CPU export of `cross-encoder/ms-marco-MiniLM-L6-v2` (about 23 MB), renamed to `model.onnx` for the loader. [Pinned model files](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/tree/739bce82df32cacea8ff0edf73ab49ae315e5a5f)

```powershell
$modelDir = '.deps/phase2-minilm'
$modelUrl = 'https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/739bce82df32cacea8ff0edf73ab49ae315e5a5f'
New-Item -ItemType Directory -Force $modelDir | Out-Null
Invoke-WebRequest "$modelUrl/tokenizer.json" -OutFile "$modelDir/tokenizer.json"
Invoke-WebRequest "$modelUrl/onnx/model_quint8_avx2.onnx" -OutFile "$modelDir/model.onnx"
Get-FileHash "$modelDir/tokenizer.json", "$modelDir/model.onnx" -Algorithm SHA256
```

| File | SHA-256 |
| --- | --- |
| `tokenizer.json` | `d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66` |
| `model.onnx` | `c80a8b34256ea453093d612e3ac48d3d965a0c0a48c7906709af8b8e28461bf9` |

The synthetic `ERR-CACHE-417` example records every stage and its scores from a live Nomic and MiniLM run. [Phase 2 query trace](docs/phase2-query-trace.json)

## Grounded answers and citation checks

`POST /v1/ask` sends the reranked passages as numbered context blocks. The generator proposes individual claims with bracketed source labels. An independent judge call checks each claim–citation pair. A successful check requires both a support ruling and an excerpt present in the cited chunk. The response lists rejected pairs in `citation_checks`. The answer text contains only claims with at least one verified citation and displays only their verified labels.

The confidence object reports three scores on a 0–1 scale:

- **Retrieval** uses the strongest reranker relevance score among the returned chunks.
- **Citation coverage** is the fraction of distinct drafted claims with at least one verified citation.
- **Completeness** is the fraction of distinct parts of the question the judge considers fully addressed by the verified claims.

Composite confidence uses 40% retrieval, 35% citation coverage, and 25% completeness. `CITATION_JUDGE_MODEL` configures the citation and completeness judge and defaults to `ANSWER_MODEL`. Fixture verification uses exact excerpts and deterministic scoring.

When retrieval confidence falls below `RETRIEVAL_CONFIDENCE_THRESHOLD` (default `0.5`), the service skips answer generation and returns `insufficient_evidence` with `found`, `missing`, and `suggested_documents`. It also abstains when every generated claim fails citation verification. A partial answer retains its verified claims and lists the unanswered parts.

## Phase 4 evaluation

The project owner approved the [52 AI-authored, source-checked cases](evaluation/ai-source-checked.jsonl) as the Phase 4 dataset substitute. The set covers 16 lookups, 12 multi-hop questions, 12 unanswerable questions, and 12 ambiguous questions. The source-checked references match the dataset and corpus hashes recorded in the [completed benchmark](evaluation/ai-benchmark.json). Its 156 per-case results include 52 results per strategy and zero recorded correctness-scoring errors. All 52 cases retain pending human-review status.

The archived report retains `mode: "pilot"`. The runner writes that label for `--pilot`, which permits unreviewed inputs. This archive is the full approved AI-authored benchmark. The four-case calibration pilot below was a separate run.

| Strategy | Correctness | Faithfulness | Expected-section recall | Citation accuracy |
| --- | ---: | ---: | ---: | ---: |
| Fixed overlap | 33.65% | 57.14% | 97.50% | 38.89% |
| Section-aware recursive | 32.69% | 55.56% | 97.50% | 41.38% |
| Semantic | 27.88% | 61.11% | 97.50% | 72.22% |

The [authoring dataset](evaluation/golden-authoring.jsonl) has 52 draft questions. Its [section catalog](evaluation/demo-corpus-sections.json) comes from the bundled incident runbook and the synthetic Phase 2 examples. Generate a catalog from the actual document directory or Zerox SQLite database to author the company benchmark:

```sh
python -m scripts.evaluate catalog --corpus path/to/corpus --output data/corpus-sections.json
```

Each JSONL line is one case. Fill in `expected_answer` after checking the source and set `author` and `review_status` to identify the manual review. Reference sections by the exact `source`, `heading`, and `page` from the catalog. A multi-hop case needs sections from two distinct documents. For an unanswerable case, leave `expected_sections` empty and describe the desired abstention in the reference answer. For an ambiguous case, state what the system should clarify and whether a conditional explanation is acceptable. Substitute questions and anchors from the company corpus for the sample prompts.

Run the benchmark on pipeline changes with the same reviewed dataset, corpus, and model settings:

```sh
python -m pytest -q
python -m scripts.evaluate run --corpus path/to/corpus --dataset path/to/reviewed-golden.jsonl --judge openai:gpt-4o --output data/eval-report.json
```

The reviewed benchmark mode requires at least 50 reviewed cases covering all four question types. The runner builds three fresh, isolated indexes from the same raw documents and evaluates the normal retrieval and answer path with fixed, recursive, and semantic chunking. Correctness uses judge findings on individual reference requirements, with the final grade computed in Python. Faithfulness checks whether the answer is supported by the retrieved passages. Retrieval relevance is section recall in the returned shortlist. Citation accuracy is the fraction of published claim–citation pairs supported by their cited chunks. The JSON report records per-case evidence, metric denominators, and leaders including ties. Faithfulness excludes abstentions, retrieval recall excludes cases without source anchors, and citation accuracy requires emitted citations.

The [four-case pilot](evaluation/pilot.jsonl) exercises the same runner with draft reference answers. Its report is labeled as a pilot:

```sh
python -m scripts.evaluate run --demo-corpus --dataset evaluation/pilot.jsonl --pilot --judge ollama:qwen2.5:0.5b --chunk-size 128 --overlap 24 --output data/phase4-pilot.json
```

The captured pilot used `EMBEDDING_MODEL=ollama:nomic-embed-text` and `RERANK_MODEL=cross-encoder:<model-directory>`. Set both `ANSWER_MODEL` and `CITATION_JUDGE_MODEL` to `ollama:qwen2.5:0.5b` to reproduce its model routing.

The [measured pilot report](evaluation/pilot-results.json) includes the judge's rationales and denominators. The small judge incorrectly scored the clear abstention as a wrong answer and misread the fixed strategy's 15-minute response. Use these pilot numbers to verify the evaluation path and inspect disagreements.

### Run the approved benchmark on changes

Install Python 3.11+, [PowerShell 7](https://learn.microsoft.com/en-us/powershell/scripting/install/install-powershell-on-windows), and [Ollama](https://ollama.com/download). From the repository root, install the Python dependencies and [download MiniLM](#download-the-measured-minilm-reranker):

```powershell
pwsh --version
python -m venv .deps/verify-env
.deps/verify-env/Scripts/python.exe -m pip install -r requirements.txt pytest
ollama pull nomic-embed-text
ollama pull qwen2.5:0.5b
ollama pull qwen2.5:3b
ollama list
```

Leave Ollama running. The commands below use the desktop app's default address `http://127.0.0.1:11434`. If you start a separate server, pass its address instead. From the repository root, start the watcher and leave it running while editing:

```powershell
.deps/verify-env/Scripts/python.exe -m scripts.watch_phase4 --ollama-url http://127.0.0.1:11434
```

The watcher runs automatically after a saved content change. It covers application Python files, dependency and runtime configuration, the sample corpus and its source trace, the evaluation runner and launcher, the approved dataset, and the calibration inputs. It groups nearby saves and runs one benchmark at a time. A save during a run causes that run to be marked failed and queues another run against the new inputs. Use `--once` to exit after the first triggered run.

Each triggered run writes `trigger.json`, `controls.json`, `run.log`, and the completed `report.json` under `data/phase4-on-change/<UTC timestamp>/`. The trigger record lists changed files, input hashes and the invoked command. It marks a run passed only after the exit code and complete report are verified. To rerun directly with the same configuration:

```powershell
pwsh -NoProfile -File scripts/phase4-local.ps1 -OllamaUrl http://127.0.0.1:11434
```

The launcher calibrates Qwen 2.5 3B, then evaluates 52 cases across the three strategies. It uses the same Nomic and MiniLM artifacts as the demo, Qwen 2.5 0.5B for both generation and live citation checks, a 4096-token context window, and a 384-token generation cap. It uses 128-character chunks with overlap 24, a 0.65 semantic boundary threshold, five final hits, 0.7/0.3 fusion weights, and a 0.5 retrieval confidence threshold. Direct reruns write `data/phase4-controls.json` and `data/phase4-rerun.json` by default. Use one local Ollama model at a time on memory-constrained machines. [Ollama server settings](https://docs.ollama.com/faq)

## Phase 5 dashboard

Start the API, Chroma, frontend, and local model services, then seed the runbook and synthetic cache documents:

```sh
docker compose up -d --build --wait
docker compose run --no-deps --rm seed
python -m pip install -r requirements.txt playwright
python -m playwright install chromium
python -m scripts.smoke_phase5
```

Open the dashboard at http://localhost:8080 and OpenAPI at http://localhost:8000/docs. Chroma is accessible only on the Compose network and stores its index in a named volume. The API uses its embedded Chroma client when `CHROMA_HOST` is unset.

| Endpoint | Response |
| --- | --- |
| `POST /v1/ask` | Verified answer, citations, evidence, and confidence by dimension |
| `GET /v1/documents` | Stored filenames, IDs, and indexed chunk counts |
| `POST /v1/ingest` | Multipart upload with optional chunk settings. Returns document ID and indexing counts |
| `POST /v1/ask/compare` | Hybrid answer and both ranked lists from the same retrieval snapshot |

The dashboard links inline citations to the corresponding hybrid chunk and displays its verified excerpt. Hybrid order reflects the relevance reranker. Dense-only order comes directly from Chroma cosine similarity, with no BM25 or reranking contribution. The seed command skips documents already stored with identical filenames and bytes. If `API_TOKEN` is configured, use the dashboard's token field and set the same environment variable when running the smoke command.

For a slower CPU-only setup, use `python -m scripts.smoke_phase5 --browser-only` to repeat the comparison and dashboard checks after the API checks have passed. The smoke test allows up to ten minutes for each live answer and checks the rankings from the dashboard's comparison response. Compose limits Ollama to one resident model and one concurrent request, and requests each distinct local model once per initialization.

## Repository layout

| Directory | Contents |
| --- | --- |
| `app/` | API, ingestion, hybrid retrieval, grounded answers, arbitration, and storage |
| `frontend/` | React dashboard, development proxy, and production Nginx configuration |
| `scripts/` | Demo seeding, API and browser smoke checks, calibration, and evaluation watcher |
| `examples/`, `evaluation/` | Runbook, reference cases, and benchmark evidence |
| `docs/` | Case study, demo recording, retrieval trace, and arbitration examples |
| `tests/` | API and pipeline regression checks |

## Portfolio cases

| Case | Expected verdict | Fixture screenshot | Live Ollama screenshot |
| --- | --- | --- | --- |
| Planted factual errors | Fail | [Fail](docs/fixture/01-factual-error.png) | [Revise](docs/live/01-factual-error.png) |
| Invalid causal inference | Revise | [Revise](docs/fixture/02-invalid-inference.png) | [Revise](docs/live/02-invalid-inference.png) |
| Technically responsive, misses the point | Revise | [Revise](docs/fixture/03-missed-intent.png) | [Revise](docs/live/03-missed-intent.png) |
| Clean response | Pass | [Pass](docs/fixture/04-clean-response.png) | [Revise](docs/live/04-clean-response.png) |

The factual case uses Canberra as Australia's capital and 1927 as the year the federal Parliament moved there. [Australia's National Capital Authority](https://www.nca.gov.au/education/canberras-history/canberra-seat-government)

```sh
python -m pip install pytest playwright
python -m playwright install chromium
python -m pytest -q
python -m scripts.run_demo --screenshots --output docs/fixture
python -m scripts.run_demo --base-url http://127.0.0.1:8000 --screenshots --output data/live-demo
```

The demo submits each case to the API, reads back its saved verdict, and exports the full JSON and a verdict card. The fixture run uses a fresh temporary database. Against a running API, the analytics export includes existing verdicts in the selected mode, so use a fresh data directory to measure just these four cases.

The captured live run used Qwen 2.5 0.5B for factuality and adjudication, SmolLM2 360M for logic, and Gemma 3 270M for completeness. It matched two of the four expected verdicts. It understated the planted factual errors and flagged a clean response. The same local runtime also verified the RAG flow against the sample runbook with Nomic embeddings and a Qwen-selected excerpt.

## What the analytics show

In the four fixture cases, completeness proposed four findings and was overruled once. Factual error and missing requirement were tied as the most frequent upheld failure types, with two each. Critics split on three verdicts and were unanimously clear on one. Agreement here means that all critics flagged at least one issue or all critics found zero issues. Failure counts measure findings, and the overrule rate uses each critic's proposed findings as its denominator. [Fixture analytics](docs/fixture/analytics.json)

The standalone baseline is the adjudicator model doing a fresh review without seeing the critic reports. The comparison counts each upheld failure type absent from that review once per verdict. The fixtures demonstrate the measurement on three missed failure types across two verdicts. In the live pilot, the adjudicator upheld seven such case-level failure types across four verdicts. Completeness contributed nine proposals and had three overruled. Factuality had the highest overrule rate at two of four. The critics split on all four cases. The false positive on the clean case and unsupported explanations show why additional upheld types alone cannot establish a detection gain. [Live analytics](docs/live/analytics.json)
