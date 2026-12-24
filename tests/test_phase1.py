import asyncio
import json
import sqlite3
from io import BytesIO
from threading import Event

import chromadb
import httpx
import numpy as np
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app import rag as rag_module
from app.documents import Section
from app.main import create_app
from app.providers import Providers
from app.rag import ChunkOptions, Rag
from app.storage import Storage


def pdf_example():
    writer = PdfWriter()
    writer.add_blank_page(500, 500)
    page = writer.add_blank_page(500, 500)
    font = DictionaryObject(
        {
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 30 30 Td (PDF evidence on page two.) Tj ET")
    page[NameObject("/Contents")] = content
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_phase1_formats_plaintext_metadata_and_reindex(tmp_path):
    samples = [
        (
            "incident.md",
            b"## Status\n\nUse **urgent** and [the runbook](https://example.com).",
            "Use urgent and the runbook.",
            "Status",
            None,
        ),
        (
            "plain.txt",
            b"Plain   maintenance notice.",
            "Plain maintenance notice.",
            None,
            None,
        ),
        (
            "page.html",
            b"<h2>Approval</h2><p>Ask the <b>team lead</b>.</p><script>discard</script>",
            "Ask the team lead.",
            "Approval",
            None,
        ),
        ("guide.pdf", pdf_example(), "PDF evidence on page two.", None, 2),
    ]
    with TestClient(create_app(tmp_path, fixture=True)) as client:
        for filename, raw, plaintext, heading, page in samples:
            response = client.post("/v1/documents", files={"file": (filename, raw)})
            assert response.status_code == 201, response.text
            document_id = response.json()["document_id"]
            with sqlite3.connect(tmp_path / "zerox.sqlite3") as db:
                saved = db.execute(
                    "SELECT filename, raw, normalized FROM documents WHERE id=?",
                    (document_id,),
                ).fetchone()
                assert saved[:2] == (filename, raw)
                expected = [{"heading": heading, "page": page, "text": plaintext}]
                assert json.loads(saved[2]) == expected
                # Simulate normalized data saved before the loader was updated.
                db.execute(
                    "UPDATE documents SET normalized='[]' WHERE id=?", (document_id,)
                )
            refreshed = client.post(
                f"/v1/documents/{document_id}/reindex", json={"strategy": "fixed"}
            )
            assert refreshed.status_code == 200, refreshed.text
            with sqlite3.connect(tmp_path / "zerox.sqlite3") as db:
                assert db.execute(
                    "SELECT content, heading, page, strategy FROM chunks WHERE document_id=?",
                    (document_id,),
                ).fetchone() == (plaintext, heading, page, "fixed")
                saved_normalized = db.execute(
                    "SELECT normalized FROM documents WHERE id=?", (document_id,)
                ).fetchone()[0]
                assert json.loads(saved_normalized) == expected


def test_phase1_chunk_strategies(tmp_path):
    async def run():
        async with httpx.AsyncClient() as client:
            rag = Rag(
                Storage(tmp_path / "test.sqlite3"),
                Providers(client),
                tmp_path / "chroma",
                fixture=True,
            )
            sections = [
                Section("First", 1, "A" * 128 + "B" * 112),
                Section("Next", 2, "Second section."),
            ]
            fixed = await rag.chunk(
                sections, ChunkOptions(strategy="fixed", chunk_size=128, overlap=32)
            )
            assert fixed[0].text[-32:] == fixed[1].text[:32]
            assert fixed[-1].heading == "Next" and fixed[-1].page == 2
            recursive = await rag.chunk(
                sections, ChunkOptions(strategy="recursive", chunk_size=128, overlap=0)
            )
            assert [len(chunk.text) for chunk in recursive] == [128, 112, 15]
            assert [chunk.heading for chunk in recursive] == ["First", "First", "Next"]
            topics = [
                Section(
                    "Operations",
                    None,
                    "Caches retain pages. Caches retain records. Penguins swim.",
                )
            ]
            split = await rag.chunk(
                topics, ChunkOptions(strategy="semantic", semantic_threshold=0.5)
            )
            joined = await rag.chunk(
                topics, ChunkOptions(strategy="semantic", semantic_threshold=0)
            )
            assert [chunk.text for chunk in split] == [
                "Caches retain pages. Caches retain records.",
                "Penguins swim.",
            ]
            assert [chunk.text for chunk in joined] == [topics[0].text]

    asyncio.run(run())


def test_phase1_openai_embeddings_and_parallel_indexes(tmp_path, monkeypatch):
    building_sparse = Event()
    building_dense = Event()
    original_bm25 = rag_module.BM25Plus
    original_upsert = chromadb.Collection.upsert

    def build_sparse(corpus):
        building_sparse.set()
        assert building_dense.wait(5), "Chroma did not start while BM25 was building"
        return original_bm25(corpus)

    def write_dense(collection, **kwargs):
        building_dense.set()
        assert building_sparse.wait(5), "BM25 did not start while Chroma was building"
        return original_upsert(collection, **kwargs)

    def openai(request):
        assert str(request.url) == "https://api.openai.com/v1/embeddings"
        body = json.loads(request.content)
        assert body == {
            "model": "text-embedding-3-small",
            "input": ["Runbook ZX-441.", "Access policy."],
        }
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0, 1]},
                    {"index": 0, "embedding": [1, 0]},
                ]
            },
        )

    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "offline-mock")
    monkeypatch.setattr(rag_module, "BM25Plus", build_sparse)
    monkeypatch.setattr(chromadb.Collection, "upsert", write_dense)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(openai)) as client:
            db = Storage(tmp_path / "test.sqlite3")
            rag = Rag(db, Providers(client), tmp_path / "chroma", fixture=False)
            raw = b"# Alert\n\nRunbook ZX-441.\n\n# Rules\n\nAccess policy."
            result = await rag.ingest("internal.md", raw, ChunkOptions())
            assert result.indexed_chunks == 2
            with db.connect() as conn:
                revision = conn.execute("SELECT revision FROM corpus").fetchone()[0]
                rows, collection, bm25 = rag.indexes(conn, revision)
            dense = collection.get(include=["metadatas", "embeddings"])
            assert dense["ids"] == [row["id"] for row in rows]
            assert bm25.corpus_size == len(rows) == 2
            assert np.argmax(bm25.get_scores(["zx-441"])) == 0
            assert dense["embeddings"].tolist() == [[1.0, 0.0], [0.0, 1.0]]
            assert dense["metadatas"][0] == {
                "source": "internal.md",
                "document_id": result.document_id,
                "chunk_index": 0,
                "section_heading": "Alert",
                "strategy": "recursive",
                "character_count": 15,
            }

    asyncio.run(run())


def test_phase1_near_duplicate_cutoff(tmp_path, monkeypatch):
    vectors = iter([[1.0, 0.0], [0.96, 0.28], [0.94, 0.341174]])

    async def embed(self, texts, purpose="search_document"):
        return rag_module.unit_vectors([next(vectors)], len(texts))

    monkeypatch.setattr(rag_module.Embedder, "embed", embed)
    with TestClient(create_app(tmp_path, fixture=True)) as client:
        results = []
        for filename, content in [
            ("a.txt", b"Original wording."),
            ("b.txt", b"Near match."),
            ("c.txt", b"Below the cosine cutoff."),
        ]:
            response = client.post("/v1/documents", files={"file": (filename, content)})
            assert response.status_code == 201, response.text
            results.append(response.json())
    original, skipped, retained = results
    assert [row["indexed_chunks"] for row in results] == [1, 0, 1]
    assert (
        skipped["duplicates"][0]["matching_chunk_id"] == f"{original['document_id']}-0"
    )
    assert 0.95 < skipped["duplicates"][0]["similarity"] < 1
    assert retained["duplicates"] == []
