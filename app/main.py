import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import compare_digest
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ValidationError

from app.answers import Answer
from app.arbitration import (
    Analytics,
    Arbitration,
    ArbitrationRequest,
    BatchRequest,
    BatchResult,
    Verdict,
)
from app.documents import InvalidDocument
from app.providers import FixtureUnavailable, ProviderError, Providers
from app.rag import (
    MAX_UPLOAD,
    RERANK_LIMIT,
    ChunkOptions,
    Hit,
    Ingested,
    Query,
    Rag,
    Strategy,
)
from app.storage import Storage


class DocumentSummary(BaseModel):
    document_id: str
    filename: str
    indexed_chunks: int


class AnswerComparison(BaseModel):
    answer: Answer
    hybrid: list[Hit]
    dense_only: list[Hit]


def create_app(data_dir: Path | None = None, *, fixture: bool | None = None) -> FastAPI:
    directory = (
        data_dir if data_dir is not None else Path(os.getenv("DATA_DIR", "data"))
    )
    fixture = os.getenv("FIXTURE_MODE", "0") == "1" if fixture is None else fixture
    mode: Literal["fixture", "live"] = "fixture" if fixture else "live"
    token = os.getenv("API_TOKEN")
    bearer = HTTPBearer(auto_error=False)

    def authorize(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ):
        if token and (
            credentials is None
            or not compare_digest(token.encode(), credentials.credentials.encode())
        ):
            raise HTTPException(
                401,
                "Valid bearer token required.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @asynccontextmanager
    async def lifespan(api):
        db = Storage(directory / "zerox.sqlite3")
        api.state.db = db
        timeout = httpx.Timeout(
            float(os.getenv("MODEL_TIMEOUT_SECONDS", "300")), connect=15
        )
        async with httpx.AsyncClient(timeout=timeout) as http:
            providers = Providers(http)
            api.state.arbitration = Arbitration(db, providers, fixture=fixture)
            api.state.rag = Rag(db, providers, directory / "chroma", fixture=fixture)
            api.state.slots = asyncio.Semaphore(2)
            yield

    api = FastAPI(
        title="Zerox RAG and Arbitration",
        version="1.0.0",
        lifespan=lifespan,
        description="Hybrid retrieval across internal documents and parallel, specialist review of LLM outputs.",
        openapi_tags=[
            {
                "name": "Arbitration",
                "description": "Evaluate responses, retrieve verdicts and analyze critic behavior.",
            },
            {
                "name": "Documents",
                "description": "Ingest and re-index the stored corpus.",
            },
            {
                "name": "Retrieval",
                "description": "Search the corpus and return verified source excerpts.",
            },
        ],
    )
    router = APIRouter(
        prefix="/v1",
        dependencies=[Depends(authorize)],
        responses={401: {"description": "Bearer token required"}},
    )
    upstream = {502: {"description": "Model provider or structured output error"}}
    missing = {404: {"description": "Record not found"}}

    @api.exception_handler(ProviderError)
    async def provider_error(_request, exc):
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @api.exception_handler(FixtureUnavailable)
    async def fixture_error(_request, exc):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @api.exception_handler(InvalidDocument)
    async def document_error(_request, exc):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @api.get("/health", tags=["Service"])
    async def health():
        """Report that the API has started and identify its configured mode."""
        return {"status": "ok", "mode": mode}

    @router.post(
        "/arbitrate", tags=["Arbitration"], status_code=201, responses=upstream
    )
    async def arbitrate(request: ArbitrationRequest) -> Verdict:
        """Audit one response and persist the full verdict."""
        async with api.state.slots:
            return await api.state.arbitration.run(request)

    @router.post("/arbitrate/batch", tags=["Arbitration"])
    async def batch(request: BatchRequest) -> list[BatchResult]:
        """Audit up to 20 responses. Return item results in input order with independent errors."""

        async def item(index, entry):
            try:
                verdict = await arbitrate(entry)
                return BatchResult(index=index, verdict=verdict, status_code=201)
            except ProviderError as exc:
                return BatchResult(index=index, error=str(exc), status_code=502)
            except FixtureUnavailable as exc:
                return BatchResult(index=index, error=str(exc), status_code=422)

        return await asyncio.gather(
            *(item(index, entry) for index, entry in enumerate(request.items))
        )

    @router.get("/arbitrations/{id}", tags=["Arbitration"], responses=missing)
    def get_verdict(id: UUID) -> Verdict:
        """Retrieve the saved verdict, including all critic reports and adjudication decisions."""
        verdict = api.state.arbitration.get(str(id))
        if verdict is None:
            raise HTTPException(404, "Verdict not found.")
        return verdict

    @router.get("/analytics", tags=["Arbitration"])
    def analytics(view: Literal["live", "fixture"] | None = None) -> Analytics:
        """Aggregate recorded findings, overrulings, agreement and standalone-baseline comparisons."""
        return api.state.arbitration.analytics(view or mode)

    @router.get("/documents", tags=["Documents"])
    def list_documents() -> list[DocumentSummary]:
        """List stored documents and their current indexed chunk counts."""
        with api.state.db.connect() as db:
            rows = db.execute("""
                SELECT documents.id AS document_id, filename, COUNT(chunks.id) AS indexed_chunks
                FROM documents LEFT JOIN chunks ON chunks.document_id = documents.id
                GROUP BY documents.id ORDER BY filename COLLATE NOCASE, documents.id
            """).fetchall()
        return [DocumentSummary(**dict(row)) for row in rows]

    @router.post("/documents", tags=["Documents"], deprecated=True, status_code=201)
    @router.post(
        "/ingest",
        tags=["Documents"],
        status_code=201,
        responses={
            **upstream,
            413: {"description": "Document exceeds the upload limit"},
        },
    )
    async def upload(
        file: Annotated[
            UploadFile,
            File(description="UTF-8 Markdown, plain text, HTML, or text-based PDF."),
        ],
        strategy: Annotated[Strategy, Form()] = "recursive",
        chunk_size: Annotated[int, Form(ge=128, le=4000)] = 1000,
        overlap: Annotated[int, Form(ge=0, le=1000)] = 120,
        semantic_threshold: Annotated[float, Form(ge=-1, le=1)] = 0.65,
    ) -> Ingested:
        """Save the raw document and its normalized sections, then index its unique chunks."""
        try:
            options = ChunkOptions(
                strategy=strategy,
                chunk_size=chunk_size,
                overlap=overlap,
                semantic_threshold=semantic_threshold,
            )
        except ValidationError as exc:
            raise HTTPException(
                422, "overlap must be smaller than chunk_size."
            ) from exc
        try:
            raw = await file.read(MAX_UPLOAD + 1)
        finally:
            await file.close()
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "Document exceeds the 10 MiB limit.")
        return await api.state.rag.ingest(file.filename or "", raw, options)

    @router.post(
        "/documents/{document_id}/reindex",
        tags=["Documents"],
        responses={**upstream, **missing},
    )
    async def reindex(document_id: str, options: ChunkOptions) -> Ingested:
        """Replace a stored document's chunks using new settings without another upload."""
        result = await api.state.rag.reindex(document_id, options)
        if result is None:
            raise HTTPException(404, "Document not found.")
        return result

    @router.post("/search", tags=["Retrieval"], responses=upstream)
    async def search(request: Query) -> list[Hit]:
        """Fuse Chroma and BM25 ranks, then rerank the shortlist for question relevance."""
        return await api.state.rag.search(request)

    @router.post("/ask", tags=["Retrieval"], responses=upstream)
    async def ask(request: Query) -> Answer:
        """Answer from retrieved context with claim-level citation checks and confidence."""
        return await api.state.rag.answer(request)

    @router.post("/ask/compare", tags=["Retrieval"], responses=upstream)
    async def ask_compare(request: Query) -> AnswerComparison:
        """Answer from hybrid results and show a cosine-ranked dense-only baseline."""
        rag = api.state.rag
        stages = await rag.retrieve(request.question)
        hybrid = await rag.rerank(request, stages.fused)
        return AnswerComparison(
            answer=await rag.answer_from_hits(request, hybrid),
            hybrid=hybrid,
            dense_only=stages.dense_chunks[: min(request.top_k, RERANK_LIMIT)],
        )

    api.include_router(router)
    return api


app = create_app()
