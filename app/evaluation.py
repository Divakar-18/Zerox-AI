import math
import re
from pathlib import Path
from statistics import mean
from typing import Literal

from pydantic import Field, model_validator

from app.answers import Answer, AnswerSettings, GroundedAnswers
from app.arbitration import Model
from app.providers import ProviderError
from app.rag import Hit

MIN_GOLDEN_CASES = 50
KINDS = {"lookup", "multi_hop", "unanswerable", "ambiguous"}
METRICS = ("correctness", "faithfulness", "retrieval_relevance", "citation_accuracy")
CLAIM_CITATIONS = re.compile(r"(.*?)((?:\s*\[[0-9]{1,3}\])+)", re.DOTALL)
CITATION_NUMBER = re.compile(r"\[([0-9]{1,3})\]")


class SourceSection(Model):
    source: str = Field(min_length=1)
    heading: str | None = None
    page: int | None = Field(default=None, ge=1)

    def key(self) -> tuple:
        return (self.source, self.heading, self.page)


class GoldenCase(Model):
    id: str = Field(min_length=1)
    kind: Literal["lookup", "multi_hop", "unanswerable", "ambiguous"]
    question: str = Field(min_length=1, max_length=2000)
    expected_behavior: Literal["answer", "abstain", "clarify"]
    expected_answer: str | None = Field(default=None, min_length=1)
    expected_sections: list[SourceSection]
    review_status: Literal["pending", "reviewed"] = "pending"
    author: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_ground_truth(self):
        if self.review_status == "reviewed" and not (
            self.author and self.expected_answer
        ):
            raise ValueError(
                "Reviewed cases require a named author and a golden answer."
            )
        if self.kind in ("lookup", "multi_hop") and not self.expected_sections:
            raise ValueError("Answerable cases require expected source sections.")
        if (
            self.kind == "multi_hop"
            and len({part.source for part in self.expected_sections}) < 2
        ):
            raise ValueError(
                "Multi-hop cases require sections from at least two documents."
            )
        if self.kind == "unanswerable" and (
            self.expected_sections or self.expected_behavior != "abstain"
        ):
            raise ValueError(
                "Unanswerable cases must expect abstention and have no supporting sections."
            )
        return self


CORRECTNESS_RUBRIC = (
    "Score answer correctness against the reference and expected behavior. "
    "Use rating 2 for correct and complete, 1 for partly correct, 0 for incorrect. "
    "For an abstention case require a clear abstention. For a clarification case apply "
    "the reference's ambiguity policy. Compare meanings, allowing paraphrases. "
    "For expected_behavior=abstain, a clear statement that the documents lack the answer "
    "earns 2 unless the response also guesses. For expected_behavior=answer, identify "
    "the required facts, including units, and compare them to the response. If all "
    "requested facts match, award 2 even with citation markers or a generic caveat. "
    "An incorrect value for the sole requested fact earns 0. Explain the comparison."
)


class RubricRating(Model):
    reason: str = Field(
        min_length=1,
        description="Quote the relevant response words and compare them to the grading evidence before choosing the score.",
    )
    rating: Literal[0, 1, 2]


def read_dataset(path: Path) -> list[GoldenCase]:
    cases = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8-sig").splitlines(), 1
    ):
        if line.strip():
            try:
                cases.append(GoldenCase.model_validate_json(line))
            except ValueError as exc:
                raise ValueError(f"{path}:{line_number}: {exc}") from exc
    if not cases or len({case.id for case in cases}) != len(cases):
        raise ValueError("The dataset must contain cases with unique IDs.")
    return cases


def validate_run(cases: list[GoldenCase], anchors: set[tuple], *, pilot: bool):
    missing_answers = sum(case.expected_answer is None for case in cases)
    reviewed = sum(case.review_status == "reviewed" for case in cases)
    if not pilot and (
        len(cases) < MIN_GOLDEN_CASES
        or reviewed != len(cases)
        or {case.kind for case in cases} != KINDS
    ):
        raise ValueError(
            f"Golden benchmark pending: {reviewed}/{len(cases)} reviewed cases. "
            "At least 50 reviewed cases covering all four question types are required."
        )
    if missing_answers:
        raise ValueError(
            f"{missing_answers} cases need reference answers before evaluation."
        )
    for case in cases:
        for item in case.expected_sections:
            if item.key() not in anchors:
                raise ValueError(
                    f"{case.id} references an unknown section: {item.key()}"
                )


def source_section(hit: Hit) -> SourceSection:
    return SourceSection(source=hit.source, heading=hit.section_heading, page=hit.page)


def retrieval_relevance(case: GoldenCase, hits: list[Hit]) -> float | None:
    expected = {section.key() for section in case.expected_sections}
    retrieved = {source_section(hit).key() for hit in hits}
    return len(expected & retrieved) / len(expected) if expected else None


class RequiredPoints(Model):
    points: list[str] = Field(min_length=1, max_length=16)


class PointDecision(Model):
    reason: str = Field(min_length=1)
    finding: Literal["satisfied", "omitted", "contradicted"]


async def score_correctness(case, candidate: str, status: str, judge: GroundedAnswers):
    reference = {
        "question": case.question,
        "expected_behavior": case.expected_behavior,
        "reference_answer": case.expected_answer,
    }
    decisions = []
    try:
        requirements = await judge.providers.generate(
            judge.judge,
            "Extract the minimum independent requirements for a correct answer using only "
            "the question and reference. List one testable fact per point, preserving exact "
            "values and roles. Include only what the question requests. For abstention, "
            "give one behavioral requirement: clearly decline to guess the unavailable "
            "information. For clarification capture the reference's acceptable alternatives "
            "as alternatives within one requirement.",
            reference,
            RequiredPoints,
        )
        points = [p.strip() for p in requirements.points]
        if not all(points) or len(set(points)) != len(points):
            raise ValueError("Judge returned blank or repeated reference points.")
        for point in points:
            decision = await judge.providers.generate(
                judge.judge,
                CORRECTNESS_RUBRIC
                + " Assess only the listed required point against the full "
                "candidate. Compare the candidate's actual assertion with the required point. "
                "If the assertion matches and is not withdrawn, mark satisfied. If absent, "
                "mark omitted. An incompatible assertion, guess in place of abstention, "
                "or explicit retraction of this point is contradicted. Give a short reason.",
                {**reference, "required_point": point, "candidate": candidate},
                PointDecision,
            )
            decisions.append({"point": point, **decision.model_dump()})
    except (ProviderError, ValueError) as exc:
        return {
            "correctness": None,
            "correctness_error": str(exc),
            "point_judgments": decisions,
        }
    satisfied = sum(d["finding"] == "satisfied" for d in decisions)
    grade = 2 if satisfied == len(points) else int(satisfied > 0)
    mismatch = (
        case.expected_behavior == "abstain"
        and status != "insufficient_evidence"
        or case.expected_behavior == "answer"
        and status == "insufficient_evidence"
    )
    if mismatch:
        grade = 0
    return {
        "correctness": grade / 2,
        "correctness_reason": "Unexpected response status."
        if mismatch
        else f"{satisfied}/{len(points)} required points satisfied.",
        "point_judgments": decisions,
    }


async def score_answer(
    case: GoldenCase, answer: Answer, hits: list[Hit], judge: GroundedAnswers
):
    correctness = await score_correctness(case, answer.answer, answer.status, judge)
    context = {index: hit.text for index, hit in enumerate(hits, start=1)}
    faithfulness = None
    if answer.status == "answered":
        faithfulness = await judge.providers.generate(
            judge.judge,
            "Score whether the factual claims in the answer follow from the retrieved chunks. "
            "Use rating 2 if all factual claims are supported, 1 if some are supported, and 0 "
            "if none are supported or the answer contradicts context. Ignore statements about "
            "insufficient evidence. Judge support from context independently of citation labels.",
            {
                "question": case.question,
                "answer": answer.answer,
                "retrieved_chunks": context,
            },
            RubricRating,
        )

    pairs = dict.fromkeys(
        (claim.strip(), int(label))
        for claim, markers in CLAIM_CITATIONS.findall(answer.answer)
        for label in CITATION_NUMBER.findall(markers)
        if claim.strip()
    )
    checks = [
        await judge.verify(claim, label, context.get(label)) for claim, label in pairs
    ]
    return {
        "id": case.id,
        "kind": case.kind,
        "question": case.question,
        "answer": answer.answer,
        "status": answer.status,
        **correctness,
        "faithfulness": faithfulness.rating / 2 if faithfulness else None,
        "faithfulness_reason": faithfulness.reason if faithfulness else None,
        "retrieval_relevance": retrieval_relevance(case, hits),
        "retrieved_sections": [source_section(hit).model_dump() for hit in hits],
        "citation_supported": sum(check.supported for check in checks),
        "citation_total": len(checks),
        "citation_checks": [check.model_dump() for check in checks],
    }


def summarize(rows: list[dict]) -> dict:
    values = {
        metric: [row[metric] for row in rows if row[metric] is not None]
        for metric in METRICS[:3]
    }
    scores = {
        metric: mean(results) if results else None for metric, results in values.items()
    }
    cited = sum(row["citation_total"] for row in rows)
    supported = sum(row["citation_supported"] for row in rows)
    scores["citation_accuracy"] = supported / cited if cited else None
    counts = {metric: len(results) for metric, results in values.items()}
    counts["citation_accuracy"] = cited
    return {"metrics": scores, "denominators": counts, "cases": rows}


def leaders(strategies: dict) -> dict:
    winners = {}
    for metric in METRICS:
        scores = {
            name: row["metrics"][metric]
            for name, row in strategies.items()
            if row["metrics"][metric] is not None
        }
        winners[metric] = [
            name
            for name, score in scores.items()
            if math.isclose(score, max(scores.values()))
        ]
    return winners


def make_judge(rag, route: str) -> GroundedAnswers:
    return GroundedAnswers(rag.providers, route, route, AnswerSettings(), fixture=False)
