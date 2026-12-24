import asyncio
import json
import sqlite3
from io import BytesIO

import httpx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from app.arbitration import (
    Arbitration,
    ArbitrationRequest,
    Review,
)
from app.demo_cases import CASES
from app.documents import load_document
from app.main import create_app
from app.rag import Rag
from app.storage import Storage


def request_for(case):
    return {
        "prompt": case["prompt"],
        "output": case["output"],
        "compare_baseline": True,
    }


def test_arbitration_batch_persistence_and_analytics(tmp_path):
    case = CASES[0]
    with TestClient(create_app(tmp_path, fixture=True)) as client:
        response = client.post("/v1/arbitrate", json=request_for(case))
        assert response.status_code == 201, response.text
        single = response.json()
        assert single["status"] == "fail"
        response = client.post(
            "/v1/arbitrate/batch",
            json={
                "items": [
                    *[request_for(case) for case in CASES[1:]],
                    {"output": "unknown fixture"},
                ]
            },
        )
        assert response.status_code == 200, response.text
        batch = response.json()
        assert [row["index"] for row in batch] == [0, 1, 2, 3]
        assert [row["verdict"]["status"] for row in batch[:3]] == [
            "revise",
            "revise",
            "pass",
        ]
        assert batch[3]["status_code"] == 422
        schema = client.get("/openapi.json").json()
        assert set(schema["paths"]) >= {
            "/v1/arbitrate",
            "/v1/arbitrate/batch",
            "/v1/arbitrations/{id}",
            "/v1/analytics",
        }
    with TestClient(create_app(tmp_path, fixture=True)) as client:
        assert client.get(f"/v1/arbitrations/{single['id']}").json() == single
        data = client.get("/v1/analytics").json()
        assert data["arbitrations"] == 4
        assert data["most_findings"] == ["completeness"]
        assert data["most_overruled"] == ["completeness"]
        assert data["upheld_failure_types"]["factual_error"] == 2
        assert data["agreement"] == {
            "unanimous": 1,
            "split": 3,
            "all_flagged": 0,
            "all_clear": 1,
            "agreement_rate": 0.25,
        }
        assert data["baseline"]["verdicts_with_missed_type"] == 2
        assert client.get("/v1/analytics?view=live").json()["arbitrations"] == 0
        assert (
            client.get(
                "/v1/arbitrations/00000000-0000-0000-0000-000000000000"
            ).status_code
            == 404
        )


def test_graph_fan_out_and_fan_in(tmp_path):
    class ConcurrentProvider:
        async def generate(self, route, instruction, payload, schema):
            if schema is Review:
                started.add(route)
                if len(started) == 3:
                    gate.set()
                await asyncio.wait_for(gate.wait(), timeout=3)
                return Review(findings=[])
            assert "findings" in payload and len(started) == 3
            return schema.model_validate({"summary": "Clear.", "decisions": {}})

    started = set()
    gate = asyncio.Event()
    arbitration = Arbitration(
        Storage(tmp_path / "test.sqlite3"), ConcurrentProvider(), fixture=False
    )
    verdict = asyncio.run(arbitration.run(ArbitrationRequest(output="A response.")))
    assert verdict.status == "pass"
    assert verdict.prompt is None


def test_adjudication_with_unknown_finding_fails_without_saving(tmp_path):
    from app.providers import ProviderError, Providers

    def upstream(request):
        body = json.loads(request.content)
        payload = json.loads(body["messages"][1]["content"])
        reply = (
            {"findings": []}
            if "findings" not in payload
            else {
                "summary": "Clear.",
                "decisions": {"logic:1": {"upheld": True, "reason": "Unknown"}},
            }
        )
        return httpx.Response(200, json={"message": {"content": json.dumps(reply)}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            arbitration = Arbitration(
                Storage(tmp_path / "test.sqlite3"), Providers(client), fixture=False
            )
            with pytest.raises(ProviderError, match="invalid structured response"):
                await arbitration.run(ArbitrationRequest(output="A response."))
            assert arbitration.analytics("live").arbitrations == 0

    asyncio.run(run())


def test_rag_ingestion_index_sync_reindex_and_answer(tmp_path):
    markdown = b"# Incident status\n\nFor P1-ALERT, send a customer status update within 15 minutes."
    search = {"question": "When is the customer status update for P1-ALERT?"}
    with TestClient(create_app(tmp_path, fixture=True)) as client:
        uploaded = client.post(
            "/v1/documents", files={"file": ("runbook.md", markdown)}
        )
        assert uploaded.status_code == 201, uploaded.text
        original = uploaded.json()
        assert original["indexed_chunks"] == 1
        hits = client.post("/v1/search", json=search).json()
        assert hits[0]["source"] == "runbook.md"
        assert hits[0]["section_heading"] == "Incident status"
        assert hits[0]["dense_rank"] == hits[0]["sparse_rank"] == 1
        assert hits[0]["rerank_score"] > 0
        answer = client.post("/v1/ask", json=search).json()
        assert answer["status"] == "answered"
        assert "15 minutes. [1]" in answer["answer"]
        assert answer["citations"][0]["chunk_id"] == hits[0]["chunk_id"]
        duplicate = client.post(
            "/v1/documents", files={"file": ("duplicate.md", markdown)}
        ).json()
        assert duplicate["indexed_chunks"] == 0
        assert duplicate["duplicates"][0]["matching_chunk_id"] == hits[0]["chunk_id"]
        assert (
            client.post(
                "/v1/documents", files={"file": ("bad.zip", b"data")}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/v1/documents",
                files={"file": ("text.txt", b"words")},
                data={"chunk_size": 128, "overlap": 140},
            ).status_code
            == 422
        )
        path = "/v1/documents/" + original["document_id"] + "/reindex"
        assert (
            client.post(path, json={"strategy": "semantic"}).json()["indexed_chunks"]
            == 1
        )
        assert (
            client.post("/v1/search", json=search).json()[0]["strategy"] == "semantic"
        )
        assert (
            client.post(path, json={"strategy": "fixed", "overlap": 10}).json()[
                "indexed_chunks"
            ]
            == 1
        )
        assert (
            client.post(
                "/v1/ask", json={"question": "Unrelated narwhal biology"}
            ).json()["status"]
            == "insufficient_evidence"
        )
    with TestClient(create_app(tmp_path, fixture=True)) as client:
        assert client.post("/v1/search", json=search).json()[0]["strategy"] == "fixed"
    with sqlite3.connect(tmp_path / "zerox.sqlite3") as database:
        raw, normalized = database.execute(
            "SELECT raw, normalized FROM documents WHERE id=?",
            (original["document_id"],),
        ).fetchone()
        assert raw == markdown and "Incident status" in normalized


def test_html_text_and_pdf_loaders():
    html = b"<h2>Runbook</h2><p>Approved by the <b>incident commander.</b></p><script>ignore me</script>"
    sections = load_document("runbook.html", html)
    assert sections[0].heading == "Runbook"
    assert "ignore me" not in sections[0].text
    assert load_document("plain.txt", b"Line one.")[0].text == "Line one."
    stream = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(500, 500)
    page = writer.add_blank_page(500, 500)
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 30 30 Td (Second page evidence.) Tj ET")
    page[NameObject("/Contents")] = content
    writer.write(stream)
    section = load_document("guide.pdf", stream.getvalue())[0]
    assert section.page == 2 and section.text == "Second page evidence."


def test_api_token(tmp_path, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "local-test")
    with TestClient(create_app(tmp_path, fixture=True)) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/v1/analytics").status_code == 401
        assert (
            client.get(
                "/v1/analytics", headers={"Authorization": "Bearer local-test"}
            ).status_code
            == 200
        )


def test_index_failure_does_not_publish_partial_ingest(tmp_path, monkeypatch):
    def fail_index(self, db, revision):
        raise RuntimeError("index assembly failed")

    with TestClient(create_app(tmp_path, fixture=True)) as client:
        uri = "/v1/documents"
        document = {"file": ("runbook.txt", b"Always follow the change controls.")}
        with monkeypatch.context() as failure:
            failure.setattr(Rag, "indexes", fail_index)
            with pytest.raises(RuntimeError, match="index assembly failed"):
                client.post(uri, files=document)
        with sqlite3.connect(tmp_path / "zerox.sqlite3") as db:
            for table in ("corpus", "chunks", "documents"):
                assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        assert client.post(uri, files=document).status_code == 201
