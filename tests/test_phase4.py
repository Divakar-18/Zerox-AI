import asyncio
from collections import Counter
from pathlib import Path

import pytest

from app.answers import (
    Answer,
    AnswerSettings,
    CitationRuling,
    Confidence,
    GroundedAnswers,
)
from app.evaluation import (
    leaders,
    read_dataset,
    retrieval_relevance,
    score_answer,
    summarize,
    validate_run,
)
from app.rag import Hit
from scripts.evaluate import catalog, load_corpus

ROOT = Path(__file__).resolve().parents[1]


def test_authoring_inventory_and_golden_review_gate():
    path = ROOT / "evaluation"
    cases = read_dataset(path / "golden-authoring.jsonl")
    pilot = read_dataset(path / "pilot.jsonl")
    inventory = catalog(load_corpus(None, demo=True))
    anchors = {(row["source"], row["heading"], row["page"]) for row in inventory}
    assert len(cases) == 52
    assert Counter(case.kind for case in cases) == {
        "lookup": 16,
        "multi_hop": 12,
        "unanswerable": 12,
        "ambiguous": 12,
    }
    assert all(
        case.review_status == "pending" and case.expected_answer is None
        for case in cases
    )
    assert {part.key() for case in cases for part in case.expected_sections} <= anchors
    with pytest.raises(ValueError, match="0/52 reviewed"):
        validate_run(cases, anchors, pilot=False)
    validate_run(pilot, anchors, pilot=True)
    with pytest.raises(ValueError, match="unknown section"):
        validate_run(pilot, set(), pilot=True)


def test_evaluator_scores_published_citations_against_the_exact_retrieved_chunks():
    """Use an offline judge stub to exercise scoring and citation-pair extraction."""
    case = read_dataset(ROOT / "evaluation/pilot.jsonl")[0]
    passage = "Send the first update within 15 minutes."
    hit = Hit(
        chunk_id="one",
        document_id="doc",
        source="incident-runbook.md",
        section_heading="P1 customer update",
        page=None,
        chunk_index=0,
        strategy="fixed",
        character_count=len(passage),
        text=passage,
        score=0.01,
        dense_rank=1,
        sparse_rank=1,
        rerank_score=0.9,
    )
    answer = Answer(
        answer=f"{passage} [1] [9]",
        status="answered",
        citations=[],
        confidence=Confidence(
            retrieval=0.9, citation_coverage=0.0, completeness=0.0, composite=0.36
        ),
        citation_checks=[],
        found=[],
        missing=[],
        suggested_documents=[],
        abstention_reason=None,
    )
    calls = []

    class StubJudge:
        async def generate(self, route, instruction, payload, schema):
            calls.append(payload)
            if schema is CitationRuling:
                assert payload == {"claim": passage, "label": 1, "chunk": passage}
                return schema(
                    supported=True, quote=passage, reason="The deadline is explicit."
                )
            if "required_point" in payload:
                return schema(
                    finding="satisfied", reason="The required deadline matches."
                )
            if "reference_answer" in payload:
                return schema(points=[passage])
            assert "reference_answer" not in payload
            assert payload["retrieved_chunks"] == {1: passage}
            return schema(rating=2, reason="The context states the deadline.")

    judge = GroundedAnswers(
        StubJudge(), "unused", "test:judge", AnswerSettings(), fixture=False
    )
    result = asyncio.run(score_answer(case, answer, [hit], judge))
    assert len(calls) == 4
    assert (
        result["correctness"]
        == result["faithfulness"]
        == result["retrieval_relevance"]
        == 1
    )
    assert retrieval_relevance(case, []) == 0
    assert result["citation_supported"] == 1 and result["citation_total"] == 2
    assert [row["supported"] for row in result["citation_checks"]] == [True, False]
    report = summarize([result])
    assert report["metrics"]["citation_accuracy"] == 0.5
    assert leaders({"fixed": report, "recursive": report})["citation_accuracy"] == [
        "fixed",
        "recursive",
    ]


def test_evaluation_excludes_unscorable_metrics_from_denominators():
    row = {
        "correctness": 1.0,
        "faithfulness": None,
        "retrieval_relevance": None,
        "citation_supported": 0,
        "citation_total": 0,
    }
    summary = summarize([row])
    assert summary["metrics"] == {
        "correctness": 1.0,
        "faithfulness": None,
        "retrieval_relevance": None,
        "citation_accuracy": None,
    }
    assert (
        summary["denominators"]["faithfulness"]
        == summary["denominators"]["citation_accuracy"]
        == 0
    )
    assert leaders({"fixed": summary})["citation_accuracy"] == []
