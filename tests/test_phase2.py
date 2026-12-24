import asyncio
import json
import math

import httpx
import pytest
from pydantic import ValidationError

from app.providers import Providers
from app.rag import ChunkOptions, FusionWeights, Query, Rag, RankedChunk, weighted_rrf
from app.storage import Storage


def test_weighted_rrf_scores_and_rank_flip():
    dense = [RankedChunk("A", "a", 0.8), RankedChunk("B", "b", 0.6)]
    sparse = [
        RankedChunk("B", "b", 6.0),
        RankedChunk("A", "a", 4.0),
        RankedChunk("C", "c", 2.0),
    ]
    scores = weighted_rrf(dense, sparse, FusionWeights(dense=0.7, sparse=0.3))
    assert scores == pytest.approx(
        {
            "A": 0.7 / 61 + 0.3 / 62,
            "B": 0.7 / 62 + 0.3 / 61,
            "C": 0.3 / 63,
        }
    )
    assert scores["A"] > scores["B"] > scores["C"]
    swapped = weighted_rrf(dense, sparse, FusionWeights(dense=0.3, sparse=0.7))
    assert swapped["B"] > swapped["A"]
    assert "C" not in weighted_rrf(dense, sparse, FusionWeights(dense=1, sparse=0))
    with pytest.raises(ValidationError, match="At least one"):
        FusionWeights(dense=0, sparse=0)


def test_phase2_retrieval_top_ten_and_judge_all_twenty(tmp_path, monkeypatch):
    """Use real Chroma and BM25. Mock the embedding and judge HTTP responses."""
    question = "ERR-SYNC-42"
    count = 24
    chunks = [
        f"Warm restart procedure entry {i:02d}."
        if i < 12
        else f"ERR-SYNC-42 recovery record {i:02d}."
        for i in range(count)
    ]
    document = "\n\n".join(
        f"# Topic {i:02d}\n\n{text}" for i, text in enumerate(chunks)
    )
    positions = {text: i for i, text in enumerate(chunks)}
    judged = {}

    def embed(text):
        vector = [0.0] * (count + 1)
        if text == question:
            vector[0] = 1.0
        else:
            i = positions[text]
            cosine = 0.85 - i * 0.025
            vector[0] = cosine
            vector[i + 1] = math.sqrt(1 - cosine**2)
        return vector

    def upstream(request):
        body = json.loads(request.content)
        if request.url.path == "/v1/embeddings":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"index": i, "embedding": embed(text)}
                        for i, text in enumerate(body["input"])
                    ]
                },
            )

        assert request.url.path == "/api/chat" and body["model"] == "phase2-judge"
        payload = json.loads(body["messages"][1]["content"])
        assert payload["question"] == question
        keys = set(payload["candidates"])
        assert keys == set(body["format"]["required"])
        assert not keys.intersection(judged)
        judged.update(
            {key: value["text"] for key, value in payload["candidates"].items()}
        )
        ratings = {key: 4 if key == "candidate_20" else 1 for key in keys}
        return httpx.Response(200, json={"message": {"content": json.dumps(ratings)}})

    monkeypatch.setenv("OPENAI_API_KEY", "offline-mock")
    monkeypatch.setenv("EMBEDDING_MODEL", "openai:text-embedding-3-small")
    monkeypatch.setenv("RERANK_MODEL", "ollama:phase2-judge")
    monkeypatch.setenv("RRF_DENSE_WEIGHT", "0.7")
    monkeypatch.setenv("RRF_SPARSE_WEIGHT", "0.3")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            rag = Rag(
                Storage(tmp_path / "test.sqlite3"),
                Providers(client),
                tmp_path / "chroma",
                fixture=False,
            )
            uploaded = await rag.ingest(
                "technical.md", document.encode(), ChunkOptions()
            )
            assert uploaded.indexed_chunks == count
            stages = await rag.retrieve(question)
            assert len(stages.dense) == len(stages.sparse) == 10
            assert [hit.chunk_id for hit in stages.dense] == [
                f"{uploaded.document_id}-{i}" for i in range(10)
            ]
            assert [hit.score for hit in stages.dense] == pytest.approx(
                [0.85 - i * 0.025 for i in range(10)], abs=1e-6
            )
            assert all(
                int(hit.chunk_id.rsplit("-", 1)[1]) >= 12 for hit in stages.sparse
            )
            sparse_scores = [hit.score for hit in stages.sparse]
            assert sparse_scores == sorted(sparse_scores, reverse=True)
            assert len(stages.fused) == 20
            assert stages.fused[0].score == pytest.approx(0.7 / 61)
            assert stages.fused[10].score == pytest.approx(0.3 / 61)

            # Follow the normal search entry point. A larger requested result
            # count must not change stage limits or exceed the final top five.
            reranked = await rag.search(Query(question=question, top_k=10))
            assert judged == {
                f"candidate_{i}": hit.text
                for i, hit in enumerate(stages.fused, start=1)
            }
            assert len(reranked) == 5
            assert reranked[0].chunk_id == stages.fused[-1].chunk_id
            assert [hit.chunk_id for hit in reranked[1:]] == [
                hit.chunk_id for hit in stages.fused[:4]
            ]

            monkeypatch.setenv("RRF_DENSE_WEIGHT", "0.3")
            monkeypatch.setenv("RRF_SPARSE_WEIGHT", "0.7")
            reconfigured = Rag(rag.db, rag.providers, rag.path, fixture=False)
            reversed_weights = await reconfigured.retrieve(question)
            assert reversed_weights.fused[0].chunk_id == stages.sparse[0].chunk_id
            assert reversed_weights.fused[0].score == pytest.approx(0.7 / 61)

    asyncio.run(run())
