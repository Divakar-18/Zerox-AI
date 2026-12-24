import os
from collections import Counter
from datetime import datetime, timezone
from typing import Literal, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field, create_model

from app.providers import Providers
from app.storage import Storage

Critic = Literal["factuality", "logic", "completeness"]
Failure = Literal[
    "factual_error",
    "unsupported_claim",
    "invalid_inference",
    "contradiction",
    "missing_requirement",
    "missed_intent",
]
Severity = Literal["minor", "major", "critical"]
CRITICS: tuple[Critic, ...] = ("factuality", "logic", "completeness")
SCOPES = {
    "factuality": "Check factual accuracy and unsupported claims. Distinguish known errors from uncertainty.",
    "logic": "Check reasoning. Identify contradictions, invalid inferences, and unjustified causal claims.",
    "completeness": "Check coverage of explicit requirements and whether the response serves the original intent.",
}
CRITIC_FAILURE_TYPES = {
    "factuality": {"factual_error", "unsupported_claim"},
    "logic": {"invalid_inference", "contradiction"},
    "completeness": {"missing_requirement", "missed_intent"},
}
DEFAULTS = {
    "factuality": "ollama:qwen2.5:3b",
    "logic": "ollama:llama3.2:3b",
    "completeness": "ollama:gemma2:2b",
    "adjudicator": "ollama:qwen2.5:3b",
}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ArbitrationRequest(Model):
    output: str = Field(
        min_length=1, max_length=10000, description="LLM response to audit."
    )
    prompt: str | None = Field(default=None, min_length=1, max_length=6000)
    compare_baseline: bool = Field(
        default=False,
        description="Also run a standalone review using the adjudicator model.",
    )


class BatchRequest(Model):
    items: list[ArbitrationRequest] = Field(min_length=1, max_length=20)


class Finding(Model):
    failure_type: Failure
    severity: Severity
    evidence: str = Field(min_length=1, max_length=1000)
    explanation: str = Field(min_length=1, max_length=1500)


class Review(Model):
    findings: list[Finding] = Field(max_length=4)


class Report(Review):
    critic: Critic
    model: str


class FindingRuling(Model):
    upheld: bool
    reason: str = Field(min_length=1, max_length=1500)


class Decision(FindingRuling):
    finding_id: str


class Adjudication(Model):
    summary: str = Field(min_length=1, max_length=2000)
    decisions: list[Decision] = Field(max_length=24)


class Verdict(Model):
    id: str
    created_at: datetime
    prompt: str | None
    output: str
    mode: Literal["live", "fixture"]
    status: Literal["pass", "revise", "fail"]
    critics: list[Report]
    adjudicator: str
    summary: str
    decisions: list[Decision]
    baseline: Review | None = None


class BatchResult(Model):
    index: int
    verdict: Verdict | None = None
    error: str | None = None
    status_code: int = 200


class CriticStats(Model):
    findings: int
    upheld: int
    overruled: int
    overruled_rate: float | None


class Agreement(Model):
    unanimous: int
    split: int
    all_flagged: int
    all_clear: int
    agreement_rate: float | None


class BaselineStats(Model):
    compared: int
    upheld_failure_types_missed_by_baseline: int
    verdicts_with_missed_type: int


class Analytics(Model):
    mode: Literal["live", "fixture"]
    arbitrations: int
    critics: dict[Critic, CriticStats]
    most_findings: list[Critic]
    most_overruled: list[Critic]
    most_overruled_rate: list[Critic]
    proposed_failure_types: dict[Failure, int]
    upheld_failure_types: dict[Failure, int]
    agreement: Agreement
    baseline: BaselineStats


class State(TypedDict, total=False):
    request: ArbitrationRequest
    factuality: Report
    logic: Report
    completeness: Report
    outcome: Adjudication


def findings_by_id(reports: list[Report]) -> dict[str, Finding]:
    return {
        f"{report.critic}:{i}": finding
        for report in reports
        for i, finding in enumerate(report.findings, start=1)
    }


class Arbitration:
    def __init__(self, db: Storage, providers: Providers, *, fixture: bool):
        self.db = db
        self.providers = providers
        self.fixture = fixture
        self.routes = {
            role: (
                "fixture:" + role
                if fixture
                else os.getenv(role.upper() + "_MODEL", route)
            )
            for role, route in DEFAULTS.items()
        }
        graph = StateGraph(State)
        for critic in CRITICS:
            graph.add_node(critic, self.critic_node(critic))
            graph.add_edge(START, critic)
        graph.add_node("adjudicator", self.adjudicate)
        graph.add_edge(list(CRITICS), "adjudicator")
        graph.add_edge("adjudicator", END)
        self.graph = graph.compile()

    async def generate(self, role, instruction, data, schema):
        if self.fixture:
            from app.demo_cases import fixture_response

            return schema.model_validate(fixture_response(role, data))
        route = "adjudicator" if role == "baseline" else role
        return await self.providers.generate(
            self.routes[route], instruction, data, schema
        )

    def critic_node(self, critic: Critic):
        async def review(state: State):
            result = await self.generate(
                critic,
                SCOPES[critic] + " Report up to four distinct material issues, "
                f"limited to these failure types: {', '.join(sorted(CRITIC_FAILURE_TYPES[critic]))}. "
                "Use one short sentence per explanation. "
                "Quote the response or original prompt as evidence when possible. "
                "Critical issues make the response unusable. Major issues require correction. "
                "Use an empty findings list if no issue is found. If the prompt is absent, limit "
                "completeness findings to gaps apparent from the response.",
                state["request"].model_dump(exclude={"compare_baseline"}),
                Review,
            )
            findings = {}
            for finding in result.findings:
                if finding.failure_type in CRITIC_FAILURE_TYPES[critic]:
                    key = (
                        finding.failure_type,
                        " ".join(finding.evidence.casefold().split()),
                    )
                    findings.setdefault(key, finding)
            return {
                critic: Report(
                    critic=critic,
                    model=self.routes[critic],
                    findings=list(findings.values()),
                )
            }

        return review

    async def adjudicate(self, state: State):
        findings = findings_by_id([state[critic] for critic in CRITICS])
        # Require every finding ID as a response property, so the model cannot omit
        # rulings or introduce IDs when the provider supports constrained generation.
        decisions_schema = create_model(
            "FindingRulings",
            __base__=Model,
            **{
                f"ruling_{i}": (FindingRuling, Field(alias=key))
                for i, key in enumerate(findings)
            },
        )
        schema = create_model(
            "AdjudicatorResponse",
            __base__=Model,
            summary=(str, Field(min_length=1, max_length=2000)),
            decisions=(decisions_schema, ...),
        )
        result = await self.generate(
            "adjudicator",
            "Independently assess each finding against the original response and prompt. "
            "Use the supplied IDs as keys in the decisions object. Set upheld to false for weak "
            "or redundant findings and explain why. Summarize the outcome. If there are no "
            "findings, return an empty decisions object.",
            {
                **state["request"].model_dump(exclude={"compare_baseline"}),
                "findings": {
                    key: value.model_dump() for key, value in findings.items()
                },
            },
            schema,
        )
        decisions = [
            Decision(finding_id=key, **ruling)
            for key, ruling in result.decisions.model_dump(by_alias=True).items()
        ]
        return {"outcome": Adjudication(summary=result.summary, decisions=decisions)}

    async def run(self, request: ArbitrationRequest) -> Verdict:
        state = await self.graph.ainvoke({"request": request})
        baseline = None
        if request.compare_baseline:
            baseline = await self.generate(
                "baseline",
                "Review this LLM response on your own for factual accuracy, logic, "
                "completeness and intent. Return up to four distinct material findings, "
                "with one short sentence per explanation, or an empty list.",
                request.model_dump(exclude={"compare_baseline"}),
                Review,
            )
        reports = [state[critic] for critic in CRITICS]
        outcome = state["outcome"]
        findings = findings_by_id(reports)
        severities = {
            findings[item.finding_id].severity
            for item in outcome.decisions
            if item.upheld
        }
        verdict = Verdict(
            id=str(uuid4()),
            created_at=datetime.now(timezone.utc),
            output=request.output,
            prompt=request.prompt,
            mode="fixture" if self.fixture else "live",
            status="fail"
            if "critical" in severities
            else "revise"
            if severities
            else "pass",
            critics=reports,
            adjudicator=self.routes["adjudicator"],
            summary=outcome.summary,
            decisions=outcome.decisions,
            baseline=baseline,
        )
        with self.db.connect() as db:
            db.execute(
                "INSERT INTO verdicts(id, payload) VALUES (?, ?)",
                (verdict.id, verdict.model_dump_json()),
            )
        return verdict

    def get(self, verdict_id: str) -> Verdict | None:
        with self.db.connect() as db:
            row = db.execute(
                "SELECT payload FROM verdicts WHERE id = ?", (verdict_id,)
            ).fetchone()
        return Verdict.model_validate_json(row["payload"]) if row else None

    def analytics(self, mode: Literal["live", "fixture"]) -> Analytics:
        proposed = Counter()
        upheld = Counter()
        counts = {critic: Counter() for critic in CRITICS}
        totals = Counter()
        with self.db.connect() as db:
            for row in db.execute(
                "SELECT payload FROM verdicts WHERE json_extract(payload, '$.mode') = ?",
                (mode,),
            ):
                verdict = Verdict.model_validate_json(row["payload"])
                totals["arbitrations"] += 1
                flags = sum(bool(report.findings) for report in verdict.critics)
                totals[{0: "all_clear", 3: "all_flagged"}.get(flags, "split")] += 1
                by_id = findings_by_id(verdict.critics)
                accepted_types = set()
                for decision in verdict.decisions:
                    critic = decision.finding_id.partition(":")[0]
                    failure_type = by_id[decision.finding_id].failure_type
                    counts[critic]["findings"] += 1
                    proposed[failure_type] += 1
                    counts[critic]["upheld" if decision.upheld else "overruled"] += 1
                    if decision.upheld:
                        upheld[failure_type] += 1
                        accepted_types.add(failure_type)
                if verdict.baseline is not None:
                    totals["compared"] += 1
                    missed = accepted_types - {
                        item.failure_type for item in verdict.baseline.findings
                    }
                    totals["missed_types"] += len(missed)
                    totals["missed_verdicts"] += bool(missed)

        critics = {
            critic: CriticStats(
                findings=group["findings"],
                upheld=group["upheld"],
                overruled=group["overruled"],
                overruled_rate=group["overruled"] / group["findings"]
                if group["findings"]
                else None,
            )
            for critic, group in counts.items()
        }

        def leaders(field):
            maximum = max(getattr(item, field) or 0 for item in critics.values())
            return [
                critic
                for critic, item in critics.items()
                if maximum and getattr(item, field) == maximum
            ]

        unanimous = totals["all_flagged"] + totals["all_clear"]
        return Analytics(
            mode=mode,
            arbitrations=totals["arbitrations"],
            critics=critics,
            most_findings=leaders("findings"),
            most_overruled=leaders("overruled"),
            most_overruled_rate=leaders("overruled_rate"),
            proposed_failure_types=dict(proposed),
            upheld_failure_types=dict(upheld),
            agreement=Agreement(
                unanimous=unanimous,
                split=totals["split"],
                all_flagged=totals["all_flagged"],
                all_clear=totals["all_clear"],
                agreement_rate=unanimous / totals["arbitrations"]
                if totals["arbitrations"]
                else None,
            ),
            baseline=BaselineStats(
                compared=totals["compared"],
                upheld_failure_types_missed_by_baseline=totals["missed_types"],
                verdicts_with_missed_type=totals["missed_verdicts"],
            ),
        )
