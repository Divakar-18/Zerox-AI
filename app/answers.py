import asyncio
import re
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field

from app.arbitration import Model

if TYPE_CHECKING:
    from app.providers import Providers
    from app.rag import Hit

GENERATION_PROMPT = (
    "Answer the question using only the numbered context blocks. Use no outside facts. "
    "Use one atomic factual claim per item. Copy a short relevant sentence when it answers "
    "the question. Cite the supporting numbered blocks by putting their label numbers in "
    "references. For inline citations [1] and [2], set references to [1, 2]. "
    "Omit related background that does not answer the question, and omit unsupported claims. "
    "Explicitly indicate insufficient information with an empty "
    "claims list if the context cannot answer any part. Do not repeat the question as a claim."
)
CITATION_PROMPT = (
    "Determine whether the cited chunk directly supports the ENTIRE claim, including "
    "qualifiers, quantities, and conditions. Judge only the chunk provided. Shared keywords "
    "or related information are insufficient. If supported, return true and copy the shortest "
    "verbatim excerpt establishing support. If unsupported, return false with an empty quote "
    "and explain what the chunk does not establish. Keep the reason to one sentence."
)
COMPLETENESS_PROMPT = (
    "Identify the distinct information requests in the question. Evaluate each once against "
    "the verified claims only. Name each fully answered request in addressed and each missing "
    "or partially answered request in missing. Keep each entry short and state no new facts."
)
CITATION_MARKER = re.compile(r"\[([0-9]{1,3})\]")
NUMERIC_LITERAL = re.compile(r"(?<!\w)[+-]?\d+(?:[.,]\d+)*")
Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
ClaimText = Annotated[str, Field(min_length=1, max_length=1000)]
Reference = Annotated[int, Field(ge=0, le=999)]
Part = Annotated[str, Field(min_length=1, max_length=300)]
Abstention = Literal["no_matches", "low_retrieval_confidence", "no_verified_claims"]


class DraftClaim(Model):
    text: ClaimText
    references: list[Reference] = Field(min_length=1, max_length=5)


class Draft(Model):
    claims: list[DraftClaim] = Field(max_length=8)


class CitationRuling(Model):
    supported: bool
    quote: str
    reason: str = Field(min_length=1)


class Completeness(Model):
    addressed: list[Part] = Field(max_length=20)
    missing: list[Part] = Field(max_length=20)


class Source(Model):
    source: str
    document_id: str


class ChunkSource(Source):
    label: int
    section_heading: str | None
    page: int | None
    chunk_id: str


class Citation(ChunkSource):
    quote: str


class RetrievedEvidence(ChunkSource):
    relevance: Score
    excerpt: str


class CitationCheck(Model):
    claim: str
    label: int
    supported: bool
    reason: str
    quote: str | None = None


class Confidence(Model):
    retrieval: Score
    citation_coverage: Score
    completeness: Score
    composite: Score


class Answer(Model):
    answer: str
    citations: list[Citation]
    status: Literal["answered", "insufficient_evidence"]
    confidence: Confidence
    citation_checks: list[CitationCheck]
    found: list[RetrievedEvidence]
    missing: list[str]
    suggested_documents: list[Source]
    abstention_reason: Abstention | None


class AnswerSettings(Model):
    retrieval_threshold: Score = 0.5
    require_numeric_evidence: bool = False


def part_key(text: str) -> str:
    return " ".join(text.casefold().rstrip(".?!").split())


class GroundedAnswers:
    def __init__(
        self,
        providers: "Providers",
        generator: str,
        judge: str,
        settings: AnswerSettings,
        *,
        fixture: bool,
    ):
        self.providers = providers
        self.generator = generator
        self.judge = judge
        self.settings = settings
        self.fixture = fixture
        self.judge_slots = asyncio.Semaphore(4)

    async def answer(
        self, question: str, hits: list["Hit"], fixture_claims: list[DraftClaim]
    ) -> Answer:
        evidence = [
            RetrievedEvidence(
                label=number,
                source=hit.source,
                document_id=hit.document_id,
                section_heading=hit.section_heading,
                page=hit.page,
                chunk_id=hit.chunk_id,
                relevance=hit.rerank_score or 0.0,
                excerpt=hit.text[:240],
            )
            for number, hit in enumerate(hits, start=1)
        ]
        retrieval = max((item.relevance for item in evidence), default=0.0)
        if not evidence or retrieval < self.settings.retrieval_threshold:
            reason = "low_retrieval_confidence" if evidence else "no_matches"
            return self.finish(question, evidence, retrieval, [], [], reason)

        context = {number: hit.text for number, hit in enumerate(hits, start=1)}
        if self.fixture:
            draft = Draft(claims=fixture_claims)
        else:
            draft = await self.providers.generate(
                self.generator,
                GENERATION_PROMPT,
                {
                    "question": question,
                    "context": [
                        f"[{number}]\nSource: {hit.source}\n"
                        f"Section: {hit.section_heading or ''}\n{hit.text}"
                        for number, hit in enumerate(hits, start=1)
                    ],
                },
                Draft,
            )
        grouped: dict[str, dict[int, None]] = {}
        for item in draft.claims:
            inline = [int(label) for label in CITATION_MARKER.findall(item.text)]
            labels = [*item.references, *inline]
            claim = " ".join(CITATION_MARKER.sub("", item.text).split())
            claim = re.sub(r"\s+([.,;:!?])", r"\1", claim)
            if claim:
                grouped.setdefault(claim, {}).update(dict.fromkeys(labels))
        parsed = [(claim, list(labels)) for claim, labels in grouped.items()]
        checks = [
            await self.verify(claim, label, context.get(label))
            for claim, labels in parsed
            for label in labels
        ]
        return await self.assemble(question, evidence, retrieval, parsed, checks)

    async def verify(self, claim: str, label: int, chunk: str | None) -> CitationCheck:
        if chunk is None:
            return CitationCheck(
                claim=claim,
                label=label,
                supported=False,
                reason="The citation label was not provided in the context.",
            )
        if self.fixture:
            ruling = CitationRuling(
                supported=True, quote=claim, reason="Exact fixture excerpt."
            )
        else:
            async with self.judge_slots:
                ruling = await self.providers.generate(
                    self.judge,
                    CITATION_PROMPT,
                    {"claim": claim, "label": label, "chunk": chunk},
                    CitationRuling,
                )
        quote = " ".join(ruling.quote.split())
        source_text = " ".join(chunk.split())
        if ruling.supported and (not quote or quote not in source_text):
            # A judge-confirmed claim that already appears verbatim is its own evidence.
            quote = claim if claim in source_text else ""
        valid_quote = bool(quote and quote in source_text)
        supported = ruling.supported and valid_quote
        reason = ruling.reason
        if ruling.supported and not valid_quote:
            reason = "The judge did not provide a verbatim supporting excerpt from the cited chunk."
        if supported and self.settings.require_numeric_evidence:
            claim_numbers = set(NUMERIC_LITERAL.findall(claim))
            if not claim_numbers.issubset(NUMERIC_LITERAL.findall(quote)):
                supported = False
                reason = "The supporting excerpt omits an explicit number in the claim."
        return CitationCheck(
            claim=claim,
            label=label,
            supported=supported,
            reason=reason,
            quote=quote if supported else None,
        )

    async def assemble(self, question, evidence, retrieval, parsed, checks) -> Answer:
        verified: list[str] = []
        citations: dict[int, Citation] = {}
        checks_iter = iter(checks)
        sources = {item.label: item for item in evidence}
        for claim, labels in parsed:
            references = []
            for _ in labels:
                check = next(checks_iter)
                if check.supported:
                    source = sources[check.label]
                    references.append(f"[{check.label}]")
                    if check.label not in citations:
                        citations[check.label] = Citation(
                            **source.model_dump(exclude={"relevance", "excerpt"}),
                            quote=check.quote,
                        )
            if references:
                verified.append(f"{claim} {' '.join(references)}")
        if not verified:
            return self.finish(
                question, evidence, retrieval, [], checks, "no_verified_claims"
            )

        if self.fixture:
            assessment = Completeness(addressed=[question], missing=[])
        else:
            async with self.judge_slots:
                assessment = await self.providers.generate(
                    self.judge,
                    COMPLETENESS_PROMPT,
                    {"question": question, "verified_claims": verified},
                    Completeness,
                )
        verified_sentences = {
            part_key(sentence)
            for claim in verified
            for sentence in re.split(
                r"(?<=[.!?])\s+", CITATION_MARKER.sub("", claim).strip()
            )
        }
        # A verbatim statement in the verified answer cannot itself be a missing part.
        missing = {
            part_key(part): part
            for part in assessment.missing
            if part_key(part) not in verified_sentences
        }
        addressed = {part_key(part) for part in assessment.addressed} - missing.keys()
        if not addressed and not missing:
            missing[question.casefold()] = question
        completeness = len(addressed) / (len(addressed) + len(missing))
        return self.finish(
            question,
            evidence,
            retrieval,
            verified,
            checks,
            None,
            list(citations.values()),
            coverage=len(verified) / len(parsed),
            completeness=completeness,
            missing=list(missing.values()),
        )

    @staticmethod
    def finish(
        question,
        evidence,
        retrieval,
        verified,
        checks,
        reason,
        citations=None,
        *,
        coverage=0.0,
        completeness=0.0,
        missing=None,
    ) -> Answer:
        missing = [question] if missing is None else missing
        suggestions = (
            {
                hit.document_id: Source(source=hit.source, document_id=hit.document_id)
                for hit in evidence
            }
            if missing
            else {}
        )
        if verified:
            answer = " ".join(verified)
            if missing:
                answer += " The indexed documents did not provide enough verified information to answer every part."
        else:
            answer = "I could not find enough verified information in the indexed documents to answer."
        return Answer(
            answer=answer,
            citations=citations or [],
            status="insufficient_evidence" if reason else "answered",
            confidence=Confidence(
                retrieval=retrieval,
                citation_coverage=coverage,
                completeness=completeness,
                composite=0.4 * retrieval + 0.35 * coverage + 0.25 * completeness,
            ),
            citation_checks=checks,
            found=evidence,
            missing=missing,
            suggested_documents=list(suggestions.values()),
            abstention_reason=reason,
        )
