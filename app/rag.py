import asyncio
import json
import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from hashlib import blake2b, sha256
from pathlib import Path
from threading import RLock
from typing import Literal
from uuid import uuid4

import chromadb
import numpy as np
from chromadb.config import Settings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pydantic import Field, create_model, model_validator
from rank_bm25 import BM25Plus

from app.answers import Answer, AnswerSettings, DraftClaim, GroundedAnswers
from app.arbitration import Model
from app.documents import InvalidDocument, Section, load_document
from app.providers import ProviderError, Providers
from app.reranking import CrossEncoder
from app.storage import Storage

Strategy = Literal["fixed", "recursive", "semantic"]
MAX_UPLOAD = 10 * 1024 * 1024
RRF_OFFSET = 60
RETRIEVAL_LIMIT = 10
FUSION_LIMIT = 20
RERANK_LIMIT = 5
JUDGE_BATCH_SIZE = 5
STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "of",
        "and",
        "is",
        "are",
        "be",
        "can",
        "should",
        "do",
        "does",
        "what",
        "when",
        "where",
        "why",
        "how",
        "to",
        "for",
        "in",
        "on",
        "it",
        "i",
        "my",
    ]
)


class ChunkOptions(Model):
    strategy: Strategy = "recursive"
    chunk_size: int = Field(default=1000, ge=128, le=4000)
    overlap: int = Field(default=120, ge=0, le=1000)
    semantic_threshold: float = Field(default=0.65, ge=-1, le=1)

    @model_validator(mode="after")
    def check_overlap(self):
        if self.overlap >= self.chunk_size:
            raise ValueError("overlap must be smaller than chunk_size")
        return self


class Duplicate(Model):
    chunk_index: int
    matching_chunk_id: str
    similarity: float


class Ingested(Model):
    document_id: str
    filename: str
    strategy: Strategy
    indexed_chunks: int
    duplicates: list[Duplicate]


class Query(Model):
    question: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(
        default=5,
        ge=1,
        le=10,
        description="Requested result count. The reranker keeps at most five.",
    )


class Hit(Model):
    chunk_id: str
    document_id: str
    source: str
    section_heading: str | None
    page: int | None
    chunk_index: int
    strategy: Strategy
    character_count: int
    text: str
    score: float
    dense_rank: int | None
    sparse_rank: int | None
    rerank_score: float | None = None


class FusionWeights(Model):
    dense: float = Field(default=0.7, ge=0, allow_inf_nan=False)
    sparse: float = Field(default=0.3, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_nonzero(self):
        if not (self.dense or self.sparse):
            raise ValueError("At least one RRF weight must be positive")
        return self


@dataclass(frozen=True)
class RankedChunk:
    chunk_id: str
    source: str
    score: float


@dataclass
class RetrievalStages:
    dense: list[RankedChunk] = field(default_factory=list)
    sparse: list[RankedChunk] = field(default_factory=list)
    fused: list[Hit] = field(default_factory=list)
    dense_chunks: list[Hit] = field(default_factory=list)


def weighted_rrf(
    dense: list[RankedChunk], sparse: list[RankedChunk], weights: FusionWeights
):
    scores: dict[str, float] = {}
    for ranking, weight in ((dense, weights.dense), (sparse, weights.sparse)):
        if weight:
            for rank, chunk in enumerate(ranking, start=1):
                contribution = weight / (RRF_OFFSET + rank)
                scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + contribution
    return scores


def tokens(text: str) -> list[str]:
    words = re.findall(r"[^\W_]+(?:[._/-][^\W_]+)*", text.casefold())
    expanded = [
        part for word in words for part in re.split(r"[._/-]", word) if part != word
    ]
    return [*words, *expanded]


def unit_vectors(vectors, expected: int) -> np.ndarray:
    try:
        array = np.asarray(vectors, dtype=np.float32)
        norms = np.linalg.norm(array, axis=1, keepdims=True)
        if (
            len(array) != expected
            or not np.isfinite(array).all()
            or not np.isfinite(norms).all()
        ):
            raise ValueError
        return array / np.where(norms > 0, norms, 1)
    except (TypeError, ValueError, IndexError) as exc:
        raise ProviderError("The embedding model returned invalid vectors.") from exc


class Embedder:
    def __init__(self, providers: Providers, route: str):
        self.providers = providers
        self.route = route

    async def embed(
        self, texts: list[str], purpose: str = "search_document"
    ) -> np.ndarray:
        vectors = []
        provider, _, model = self.route.partition(":")
        for start in range(0, len(texts), 64):
            batch = texts[start : start + 64]
            try:
                if provider == "openai" and model:
                    data = await self.providers.post(
                        "https://api.openai.com/v1/embeddings",
                        {"model": model, "input": batch},
                        self.providers.openai_headers(),
                    )
                    rows = sorted(data["data"], key=lambda item: item["index"])
                    if [item["index"] for item in rows] != list(range(len(batch))):
                        raise ValueError
                    vectors.extend(item["embedding"] for item in rows)
                elif provider == "ollama" and model:
                    url = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
                    if model.split(":", 1)[0] == "nomic-embed-text":
                        batch = [f"{purpose}: {text}" for text in batch]
                    data = await self.providers.post(
                        url + "/api/embed",
                        {"model": model, "input": batch, "truncate": False},
                    )
                    if len(data["embeddings"]) != len(batch):
                        raise ValueError
                    vectors.extend(data["embeddings"])
                elif self.route == "fixture:hash-v1":
                    for item in batch:
                        vector = [0.0] * 512
                        for word, count in Counter(tokens(item)).items():
                            position = int.from_bytes(
                                blake2b(word.encode(), digest_size=4).digest(), "little"
                            )
                            vector[position % len(vector)] += count
                        vectors.append(vector)
                else:
                    raise ProviderError(
                        "EMBEDDING_MODEL must specify an OpenAI or Ollama embedding route."
                    )
            except (KeyError, TypeError, ValueError) as exc:
                raise ProviderError(
                    "The embedding provider returned an invalid response."
                ) from exc
        return unit_vectors(vectors, len(texts))


class Rag:
    def __init__(self, db: Storage, providers: Providers, path: Path, *, fixture: bool):
        self.db = db
        self.providers = providers
        self.fixture = fixture
        self.embedder = Embedder(
            providers,
            "fixture:hash-v1"
            if fixture
            else os.getenv("EMBEDDING_MODEL", "openai:text-embedding-3-small"),
        )
        self.generator = os.getenv("ANSWER_MODEL", "openai:gpt-4o")
        self.reranker = os.getenv("RERANK_MODEL", self.generator)
        self.answers = GroundedAnswers(
            providers,
            self.generator,
            os.getenv("CITATION_JUDGE_MODEL", self.generator),
            AnswerSettings(
                retrieval_threshold=os.getenv("RETRIEVAL_CONFIDENCE_THRESHOLD", "0.5"),
                require_numeric_evidence=(
                    os.getenv("CITATION_REQUIRE_NUMERIC_EVIDENCE", "0") == "1"
                ),
            ),
            fixture=fixture,
        )
        self.cross_encoder = (
            CrossEncoder(Path(self.reranker.removeprefix("cross-encoder:")))
            if not fixture and self.reranker.startswith("cross-encoder:")
            else None
        )
        self.fusion_weights = FusionWeights(
            dense=os.getenv("RRF_DENSE_WEIGHT", "0.7"),
            sparse=os.getenv("RRF_SPARSE_WEIGHT", "0.3"),
        )
        self.path = path
        self.lock = RLock()
        self.client = None
        self.snapshot = None

    async def chunk(
        self, sections: list[Section], options: ChunkOptions
    ) -> list[Section]:
        result = []
        size, overlap = options.chunk_size, options.overlap
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=size, chunk_overlap=overlap
        )
        for section in sections:
            if options.strategy == "fixed":
                pieces = []
                for offset in range(0, len(section.text), size - overlap):
                    pieces.append(section.text[offset : offset + size])
                    if offset + size >= len(section.text):
                        break
            elif options.strategy == "recursive":
                pieces = splitter.split_text(section.text)
            else:
                sentences = re.split(r"(?<=[.!?])\s+|\n\n+", section.text)
                sentences = [
                    piece
                    for sentence in sentences
                    if sentence.strip()
                    for piece in splitter.split_text(sentence)
                ]
                vectors = await self.embedder.embed(sentences, purpose="clustering")
                pieces = []
                group = sentences[0]
                for i, sentence in enumerate(sentences[1:], start=1):
                    similarity = float(vectors[i - 1] @ vectors[i])
                    if (
                        similarity < options.semantic_threshold
                        or len(group) + len(sentence) + 1 > size
                    ):
                        pieces.append(group)
                        group = sentence
                    else:
                        group += " " + sentence
                pieces.append(group)
            result.extend(
                Section(section.heading, section.page, piece.strip())
                for piece in pieces
                if piece.strip()
            )
        return result

    async def ingest(
        self, filename: str, raw: bytes, options: ChunkOptions
    ) -> Ingested:
        filename = filename.replace("\\", "/").rsplit("/", 1)[-1][:250]
        sections = await asyncio.to_thread(load_document, filename, raw)
        document_id = sha256(filename.encode() + b"\0" + raw).hexdigest()
        return await self.index(document_id, filename, raw, sections, options)

    async def reindex(self, document_id: str, options: ChunkOptions) -> Ingested | None:
        with self.db.connect() as db:
            row = db.execute(
                "SELECT filename, raw FROM documents WHERE id=?", (document_id,)
            ).fetchone()
        if row is None:
            return None
        sections = await asyncio.to_thread(load_document, row["filename"], row["raw"])
        return await self.index(
            document_id, row["filename"], row["raw"], sections, options
        )

    async def index(self, document_id, filename, raw, sections, options) -> Ingested:
        chunks = await self.chunk(sections, options)
        if not chunks or len(chunks) > 4000:
            raise InvalidDocument(
                "Choose chunk settings that produce between 1 and 4,000 chunks."
            )
        embeddings = await self.embedder.embed([item.text for item in chunks])
        return await asyncio.to_thread(
            self.commit,
            document_id,
            filename,
            raw,
            sections,
            chunks,
            embeddings,
            options.strategy,
        )

    def check_model(self, db):
        corpus = db.execute(
            "SELECT revision, embedding_model FROM corpus WHERE id=1"
        ).fetchone()
        if corpus and corpus["embedding_model"] != self.embedder.route:
            raise ProviderError(
                "This corpus uses a different embedding model. Use a separate data directory."
            )
        return corpus

    def commit(
        self, document_id, filename, raw, sections, chunks, embeddings, strategy
    ):
        with self.lock, self.db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.check_model(db)
            existing = db.execute(
                "SELECT id, embedding FROM chunks WHERE document_id != ? ORDER BY id",
                (document_id,),
            ).fetchall()
            ids = [row["id"] for row in existing]
            vectors = np.empty(
                (len(existing) + len(chunks), embeddings.shape[1]), dtype=np.float32
            )
            if existing:
                stored = np.asarray(
                    [json.loads(row["embedding"]) for row in existing], dtype=np.float32
                )
                if stored.shape[1] != embeddings.shape[1]:
                    raise ProviderError(
                        "The embedding model changed vector dimensions."
                    )
                vectors[: len(existing)] = stored
            duplicates = []
            pending = []
            for position, (chunk, vector) in enumerate(
                zip(chunks, embeddings, strict=True)
            ):
                if ids:
                    scores = vectors[: len(ids)] @ vector
                    best = int(scores.argmax())
                    if scores[best] > 0.95:
                        duplicates.append(
                            Duplicate(
                                chunk_index=position,
                                matching_chunk_id=ids[best],
                                similarity=min(1.0, float(scores[best])),
                            )
                        )
                        continue
                chunk_id = f"{document_id}-{position}"
                vectors[len(ids)] = vector
                ids.append(chunk_id)
                pending.append(
                    (
                        chunk_id,
                        document_id,
                        position,
                        chunk.heading,
                        chunk.page,
                        strategy,
                        chunk.text,
                        json.dumps(vector.tolist()),
                    )
                )
            db.execute(
                """
                INSERT INTO documents VALUES (?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET normalized=excluded.normalized
                """,
                (
                    document_id,
                    filename,
                    raw,
                    json.dumps([asdict(item) for item in sections]),
                ),
            )
            db.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
            db.executemany("INSERT INTO chunks VALUES (?,?,?,?,?,?,?,?)", pending)
            revision = uuid4().hex
            db.execute(
                "INSERT OR REPLACE INTO corpus VALUES (1,?,?)",
                (revision, self.embedder.route),
            )
            self.indexes(db, revision)
        return Ingested(
            document_id=document_id,
            filename=filename,
            strategy=strategy,
            indexed_chunks=len(pending),
            duplicates=duplicates,
        )

    def indexes(self, db, revision):
        if self.snapshot and self.snapshot[0] == revision:
            return self.snapshot[1:]
        rows = db.execute("""
            SELECT chunks.*, filename FROM chunks JOIN documents ON documents.id=chunks.document_id
            ORDER BY chunks.id
        """).fetchall()
        if not rows:
            return [], None, None
        terms = [tokens(row["content"]) or [""] for row in rows]
        with ThreadPoolExecutor(max_workers=1) as executor:
            sparse_build = executor.submit(BM25Plus, terms)
            collection = self.dense_index(rows, revision)
            sparse = sparse_build.result()
        for previous in self.client.list_collections():
            if previous.name.startswith("corpus-") and previous.name != collection.name:
                self.client.delete_collection(previous.name)
        self.snapshot = (
            revision,
            rows,
            collection,
            sparse,
        )
        return self.snapshot[1:]

    def dense_index(self, rows: list, revision: str):
        if self.client is None:
            settings = Settings(anonymized_telemetry=False)
            host = os.getenv("CHROMA_HOST")
            if host:
                self.client = chromadb.HttpClient(
                    host=host,
                    port=int(os.getenv("CHROMA_PORT", "8000")),
                    settings=settings,
                )
            else:
                self.client = chromadb.PersistentClient(
                    path=str(self.path), settings=settings
                )
        name = "corpus-" + revision
        collection = self.client.get_or_create_collection(
            name,
            configuration={"hnsw": {"space": "cosine"}},
            embedding_function=None,
        )
        if collection.count() != len(rows):
            for start in range(0, len(rows), 500):
                group = rows[start : start + 500]
                collection.upsert(
                    ids=[row["id"] for row in group],
                    documents=[row["content"] for row in group],
                    embeddings=[json.loads(row["embedding"]) for row in group],
                    metadatas=[
                        {
                            key: value
                            for key, value in {
                                "source": row["filename"],
                                "document_id": row["document_id"],
                                "chunk_index": row["position"],
                                "section_heading": row["heading"],
                                "page": row["page"],
                                "strategy": row["strategy"],
                                "character_count": len(row["content"]),
                            }.items()
                            if value is not None
                        }
                        for row in group
                    ],
                )
        return collection

    def rankings(self, question: str, vector: list[float]) -> RetrievalStages:
        with self.lock, self.db.connect() as db:
            db.execute("BEGIN")
            corpus = self.check_model(db)
            if not corpus:
                return RetrievalStages()
            rows, collection, sparse = self.indexes(db, corpus["revision"])
            if not rows:
                return RetrievalStages()
            limit = min(len(rows), RETRIEVAL_LIMIT)
            by_id = {row["id"]: row for row in rows}
            result = collection.query(
                query_embeddings=[vector], n_results=limit, include=["distances"]
            )
            dense_hits = [
                RankedChunk(key, by_id[key]["filename"], 1.0 - distance)
                for key, distance in zip(
                    result["ids"][0], result["distances"][0], strict=True
                )
            ]
            scores = sparse.get_scores(tokens(question))
            sparse_hits = [
                RankedChunk(rows[i]["id"], rows[i]["filename"], float(scores[i]))
                for i in sorted(range(len(rows)), key=lambda i: -scores[i])[:limit]
            ]
            dense = {hit.chunk_id: rank for rank, hit in enumerate(dense_hits, start=1)}
            lexical = {
                hit.chunk_id: rank for rank, hit in enumerate(sparse_hits, start=1)
            }
            fused = weighted_rrf(dense_hits, sparse_hits, self.fusion_weights)

            def hit(key: str, score: float, sparse_rank: int | None) -> Hit:
                row = by_id[key]
                return Hit(
                    chunk_id=key,
                    document_id=row["document_id"],
                    source=row["filename"],
                    section_heading=row["heading"],
                    page=row["page"],
                    chunk_index=row["position"],
                    strategy=row["strategy"],
                    character_count=len(row["content"]),
                    text=row["content"],
                    score=score,
                    dense_rank=dense.get(key),
                    sparse_rank=sparse_rank,
                )

            return RetrievalStages(
                dense=dense_hits,
                sparse=sparse_hits,
                fused=[
                    hit(key, fused[key], lexical.get(key))
                    for key in sorted(fused, key=lambda key: (-fused[key], key))[
                        :FUSION_LIMIT
                    ]
                ],
                dense_chunks=[hit(row.chunk_id, row.score, None) for row in dense_hits],
            )

    async def retrieve(self, question: str) -> RetrievalStages:
        with self.db.connect() as db:
            if not self.check_model(db):
                return RetrievalStages()
        vector = (await self.embedder.embed([question], purpose="search_query"))[
            0
        ].tolist()
        return await asyncio.to_thread(self.rankings, question, vector)

    async def search(self, request: Query) -> list[Hit]:
        stages = await self.retrieve(request.question)
        return await self.rerank(request, stages.fused)

    async def rerank(self, request: Query, hits: list[Hit]) -> list[Hit]:
        if not hits:
            return []
        if self.fixture:
            terms = set(tokens(request.question)) - STOP
            for hit in hits:
                hit.rerank_score = len(terms.intersection(tokens(hit.text))) / max(
                    1, len(terms)
                )
        elif self.cross_encoder is not None:
            scores = await asyncio.to_thread(
                self.cross_encoder.score,
                request.question,
                [
                    "\n".join(filter(None, (hit.section_heading, hit.text)))
                    for hit in hits
                ],
            )
            for hit, score in zip(hits, scores, strict=True):
                hit.rerank_score = score
        else:
            for start in range(0, len(hits), JUDGE_BATCH_SIZE):
                batch = hits[start : start + JUDGE_BATCH_SIZE]
                candidates = {
                    f"candidate_{index}": {
                        "heading": hit.section_heading,
                        "text": hit.text,
                    }
                    for index, hit in enumerate(batch, start=start + 1)
                }
                schema = create_model(
                    "RelevanceRatings",
                    __base__=Model,
                    **{key: (Literal[0, 1, 2, 3, 4], ...) for key in candidates},
                )
                result = await self.providers.generate(
                    self.reranker,
                    "Rate each chunk independently for relevance to the question. "
                    "Use 0 for unrelated, 1 for tangential, 2 for partial evidence, "
                    "3 for strong evidence, and 4 when the chunk directly answers the question. "
                    "Return one integer score for each supplied candidate key.",
                    {"question": request.question, "candidates": candidates},
                    schema,
                )
                for hit, key in zip(batch, candidates, strict=True):
                    hit.rerank_score = getattr(result, key) / 4
        return sorted(hits, key=lambda hit: -(hit.rerank_score or 0))[
            : min(request.top_k, RERANK_LIMIT)
        ]

    async def answer(self, request: Query) -> Answer:
        hits = await self.search(request)
        return await self.answer_from_hits(request, hits)

    async def answer_from_hits(self, request: Query, hits: list[Hit]) -> Answer:
        """Generate from the exact retrieved chunks, also available to the evaluator."""
        fixture_claims = []
        if self.fixture:
            terms = set(tokens(request.question)) - STOP
            fixture_claims = [
                DraftClaim(text=sentence, references=[label])
                for label, hit in enumerate(hits, start=1)
                for sentence in re.split(r"(?<=[.!?])\s+|\n+", hit.text)
                if sentence.strip()
                and len(sentence) <= 990
                and terms.intersection(tokens(sentence))
            ][:3]
        return await self.answers.answer(request.question, hits, fixture_claims)
