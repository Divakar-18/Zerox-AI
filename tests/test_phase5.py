from fastapi.testclient import TestClient

from app.main import create_app


def test_phase5_routes_and_comparison_keep_citation_order(tmp_path, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "test-token")
    monkeypatch.delenv("CHROMA_HOST", raising=False)
    monkeypatch.setenv("RETRIEVAL_CONFIDENCE_THRESHOLD", "0")
    with TestClient(create_app(tmp_path, fixture=True)) as client:
        paths = client.get("/openapi.json").json()["paths"]
        assert "post" in paths["/v1/ask"]
        assert "get" in paths["/v1/documents"]
        assert "post" in paths["/v1/ingest"]
        assert client.get("/v1/documents").status_code == 401
        client.headers["Authorization"] = "Bearer test-token"
        ingested = client.post(
            "/v1/ingest",
            files={
                "file": (
                    "runbook.md",
                    b"# P1\nSend the first update within 15 minutes.",
                )
            },
        )
        assert ingested.status_code == 201
        assert client.get("/v1/documents").json() == [
            {
                "document_id": ingested.json()["document_id"],
                "filename": "runbook.md",
                "indexed_chunks": 1,
            }
        ]
        question = {"question": "When should I send the first update?"}
        answer = client.post("/v1/ask", json=question)
        compared = client.post("/v1/ask/compare", json=question)
        assert answer.status_code == compared.status_code == 200
        result = compared.json()
        assert result["answer"] == answer.json()
        assert "15 minutes" in result["answer"]["answer"]
        citation = result["answer"]["citations"][0]
        assert (
            citation["chunk_id"] == result["hybrid"][citation["label"] - 1]["chunk_id"]
        )
        dense = result["dense_only"][0]
        assert dense["dense_rank"] == 1
        assert dense["sparse_rank"] is None and dense["rerank_score"] is None
