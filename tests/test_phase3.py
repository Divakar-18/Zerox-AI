import json

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers import Providers
from app.rag import Hit, Rag


def hit(number, text, relevance):
    return Hit(
        chunk_id=f"chunk-{number}",
        document_id=f"doc-{number}",
        source=f"runbook-{number}.md",
        section_heading="Incident response",
        page=None,
        chunk_index=0,
        strategy="recursive",
        character_count=len(text),
        text=text,
        score=0.01,
        dense_rank=number,
        sparse_rank=number,
        rerank_score=relevance,
    )


@pytest.fixture
def configure(monkeypatch):
    monkeypatch.setenv("ANSWER_MODEL", "ollama:phase3-answer")
    monkeypatch.setenv("CITATION_JUDGE_MODEL", "ollama:phase3-judge")
    monkeypatch.setenv("RERANK_MODEL", "ollama:phase3-reranker")
    monkeypatch.setenv("RETRIEVAL_CONFIDENCE_THRESHOLD", "0.5")


def test_phase3_checks_each_pair_and_scores_only_grounded_answer(
    tmp_path, monkeypatch, configure
):
    timing = "Send the first customer update within 15 minutes."
    ownership = "The communications team posts status page updates."
    calls = []
    question = "When is the first update and who handles escalation?"

    async def search(self, request):
        return [hit(1, timing, 0.8), hit(2, ownership, 0.7)]

    async def post(self, url, data, headers=None):
        payload = json.loads(data["messages"][1]["content"])
        instruction = data["messages"][0]["content"]
        calls.append((data["model"], payload))
        if "context" in payload:
            assert data["model"] == "phase3-answer"
            assert "using only the numbered context" in instruction
            assert payload["context"][0].startswith("[1]\n")
            assert payload["context"][1].startswith("[2]\n")
            response = {
                "claims": [
                    {"text": timing, "references": [1, 2, 99]},
                    {"text": "Escalate to Finance.", "references": [2]},
                    {"text": "The owner is Legal.", "references": [0]},
                ]
            }
        elif "chunk" in payload:
            assert data["model"] == "phase3-judge"
            if payload["claim"] == timing and payload["label"] == 1:
                assert payload["chunk"] == timing
                response = {
                    "supported": True,
                    "quote": "The first update is due in 15 minutes.",
                    "reason": "It specifies the deadline.",
                }
            elif payload["claim"] == timing:
                assert payload["chunk"] == ownership
                response = {
                    "supported": False,
                    "quote": "",
                    "reason": "There is no deadline here.",
                }
            else:
                response = {
                    "supported": True,
                    "quote": "Finance handles escalation.",
                    "reason": "Direct support.",
                }
        else:
            assert data["model"] == "phase3-judge"
            assert payload["verified_claims"] == [f"{timing} [1]"]
            response = {
                "addressed": ["First update deadline"],
                "missing": ["Escalation owner", timing],
            }
        return {"message": {"content": json.dumps(response)}}

    monkeypatch.setattr(Rag, "search", search)
    monkeypatch.setattr(Providers, "post", post)
    with TestClient(create_app(tmp_path, fixture=False)) as client:
        response = client.post("/v1/ask", json={"question": question})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "answered"
    assert result["answer"].startswith(f"{timing} [1]")
    assert "Finance" not in result["answer"] and "[99]" not in result["answer"]
    assert result["missing"] == ["Escalation owner"]
    assert [entry["label"] for entry in result["citations"]] == [1]
    assert result["citations"][0]["quote"] == timing
    checks = result["citation_checks"]
    assert [(check["label"], check["supported"]) for check in checks] == [
        (1, True),
        (2, False),
        (99, False),
        (2, False),
        (0, False),
    ]
    assert "verbatim" in checks[3]["reason"]
    assert sum("chunk" in payload for _, payload in calls) == 3
    assert result["confidence"] == pytest.approx(
        {
            "retrieval": 0.8,
            "citation_coverage": 1 / 3,
            "completeness": 0.5,
            "composite": 0.4 * 0.8 + 0.35 / 3 + 0.25 * 0.5,
        }
    )


@pytest.mark.parametrize(
    "strict,seconds,supported", [(False, 900, True), (True, 900, False), (True, 120, True)]
)
def test_optional_numeric_citation_check(
    tmp_path, monkeypatch, configure, strict, seconds, supported
):
    excerpt = "A retry is allowed after 120 seconds."
    monkeypatch.setenv("CITATION_REQUIRE_NUMERIC_EVIDENCE", str(int(strict)))

    async def search(self, request):
        return [hit(1, excerpt, 0.9)]

    async def post(self, url, data, headers=None):
        payload = json.loads(data["messages"][1]["content"])
        if "context" in payload:
            result = {
                "claims": [
                    {"text": f"A retry is allowed after {seconds} seconds.", "references": [1]}
                ]
            }
        elif "chunk" in payload:
            result = {
                "supported": True,
                "quote": excerpt,
                "reason": "It gives the retry timing.",
            }
        else:
            result = {"addressed": ["Retry delay"], "missing": []}
        return {"message": {"content": json.dumps(result)}}

    monkeypatch.setattr(Rag, "search", search)
    monkeypatch.setattr(Providers, "post", post)
    with TestClient(create_app(tmp_path, fixture=False)) as client:
        response = client.post("/v1/ask", json={"question": "When can I retry?"})

    assert response.status_code == 200
    result = response.json()
    check = result["citation_checks"][0]
    assert check["supported"] == supported
    assert check["quote"] == (excerpt if supported else None)
    if not supported:
        assert "explicit number" in check["reason"]
        assert result["status"] == "insufficient_evidence"


@pytest.mark.parametrize("relevance", [None, 0.49])
def test_phase3_weak_retrieval_abstains_before_generation(
    tmp_path, monkeypatch, configure, relevance
):
    question = "Where is the hardware inventory?"

    async def search(self, request):
        return (
            []
            if relevance is None
            else [hit(1, "Access requests go to the service desk.", relevance)]
        )

    async def post(self, url, data, headers=None):
        pytest.fail(
            "The answer generator and judge must be skipped below the threshold"
        )

    monkeypatch.setattr(Rag, "search", search)
    monkeypatch.setattr(Providers, "post", post)
    with TestClient(create_app(tmp_path, fixture=False)) as client:
        response = client.post("/v1/ask", json={"question": question})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "insufficient_evidence"
    assert result["missing"] == [question]
    assert result["abstention_reason"] == (
        "no_matches" if relevance is None else "low_retrieval_confidence"
    )
    assert result["confidence"]["retrieval"] == (relevance or 0)
    assert result["citations"] == result["citation_checks"] == []
    assert (
        len(result["found"])
        == len(result["suggested_documents"])
        == int(relevance is not None)
    )
    if relevance is not None:
        assert (
            result["found"][0]["excerpt"] == "Access requests go to the service desk."
        )
        assert result["suggested_documents"][0]["source"] == "runbook-1.md"


def test_phase3_abstains_when_no_citation_supports_a_claim(
    tmp_path, monkeypatch, configure
):
    async def search(self, request):
        return [hit(1, "The broker retries every five minutes.", 0.9)]

    async def post(self, url, data, headers=None):
        payload = json.loads(data["messages"][1]["content"])
        if "context" in payload:
            result = {
                "claims": [
                    {
                        "text": "The broker retries every ten minutes.",
                        "references": [1],
                    },
                ]
            }
        elif "chunk" in payload:
            result = {
                "supported": False,
                "quote": "",
                "reason": "The interval is five minutes.",
            }
        else:
            pytest.fail("Completeness must not score a rejected answer")
        return {"message": {"content": json.dumps(result)}}

    monkeypatch.setattr(Rag, "search", search)
    monkeypatch.setattr(Providers, "post", post)
    question = "How often does the broker retry?"
    with TestClient(create_app(tmp_path, fixture=False)) as client:
        response = client.post("/v1/ask", json={"question": question})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["abstention_reason"] == "no_verified_claims"
    assert result["missing"] == [question]
    assert "ten minutes" not in result["answer"]
    assert result["citations"] == []
    assert result["citation_checks"][0]["supported"] is False
