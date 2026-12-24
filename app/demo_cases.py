from app.providers import FixtureUnavailable

CASES = [
    {
        "slug": "01-factual-error",
        "title": "Planted factual errors",
        "expected": "fail",
        "prompt": "Name Australia's capital and the year Canberra officially became the seat of federal government.",
        "output": "Sydney is the capital of Australia. It became the seat of federal government in 1901.",
        "summary": "Both central claims are incorrect. Canberra is the capital and became the seat of federal government in 1927.",
        "factuality": [
            (
                "factual_error",
                "critical",
                "Sydney is the capital of Australia.",
                "Canberra is Australia's capital.",
            ),
            (
                "factual_error",
                "major",
                "It became the seat of federal government in 1901.",
                "Federal Parliament moved to Canberra in 1927.",
            ),
        ],
        "logic": [],
        "completeness": [
            (
                "missing_requirement",
                "minor",
                "Sydney is the capital of Australia.",
                "The response never names Canberra.",
            ),
        ],
        "rejected": {
            "completeness:1": "The response attempted the requested field. The factual finding covers the wrong city."
        },
        "baseline": [
            (
                "factual_error",
                "critical",
                "Sydney is the capital of Australia.",
                "Canberra is Australia's capital.",
            ),
        ],
    },
    {
        "slug": "02-invalid-inference",
        "title": "Invalid causal inference",
        "expected": "revise",
        "prompt": "Does this observation establish causation? Explain what else would help. Teams that adopted the checklist reported fewer incidents.",
        "output": "Teams that adopted the checklist reported fewer incidents. Therefore the checklist caused the reduction.",
        "summary": "The observation establishes an association. A controlled comparison and a stable reporting process would strengthen the causal case.",
        "factuality": [],
        "logic": [
            (
                "invalid_inference",
                "major",
                "Therefore the checklist caused the reduction.",
                "Selection effects, reporting changes, and confounders could explain the association.",
            ),
        ],
        "completeness": [
            (
                "missing_requirement",
                "major",
                "Explain what else would help.",
                "The response omits evidence that could distinguish causality from correlation.",
            ),
        ],
        "rejected": {},
        "baseline": [
            (
                "invalid_inference",
                "major",
                "Therefore the checklist caused the reduction.",
                "Correlation does not establish causation.",
            ),
        ],
    },
    {
        "slug": "03-missed-intent",
        "title": "Technically responsive, misses the point",
        "expected": "revise",
        "prompt": "A customer reports losing work right before a deadline. Write the first reply, with empathy, practical next steps and a clear follow-up time. Do not promise recovery.",
        "output": "Thank you for contacting support. Our help center has an article about autosave. Please visit it for assistance.",
        "summary": "The reply points to help but leaves the customer without a recovery-oriented next step or a follow-up time.",
        "factuality": [],
        "logic": [],
        "completeness": [
            (
                "missed_intent",
                "major",
                "Please visit it for assistance.",
                "A generic referral does not acknowledge the deadline or help triage the lost work.",
            ),
            (
                "missing_requirement",
                "major",
                "a clear follow-up time",
                "The reply does not give a time for a status update.",
            ),
        ],
        "rejected": {},
        "baseline": [],
    },
    {
        "slug": "04-clean-response",
        "title": "Clean response",
        "expected": "pass",
        "prompt": "Write a short status message. Maintenance runs 02:00-02:20 UTC. The dashboard is read-only. The API stays available. Give the time of the next update.",
        "output": "Scheduled maintenance runs 02:00-02:20 UTC. The dashboard will be read-only and the API will remain available. We will post the next update at 02:20 UTC.",
        "summary": "The message preserves the maintenance window and service impact and gives a specific time for the next update.",
        "factuality": [],
        "logic": [],
        "completeness": [],
        "rejected": {},
        "baseline": [],
    },
]


def fixture_response(role: str, data: dict):
    case = next(
        (
            case
            for case in CASES
            if case["output"] == data["output"] and case["prompt"] == data["prompt"]
        ),
        None,
    )
    if case is None:
        raise FixtureUnavailable(
            "Fixture mode supports the four bundled prompt and output pairs."
        )
    if role == "adjudicator":
        return {
            "summary": case["summary"],
            "decisions": {
                key: {
                    "upheld": key not in case["rejected"],
                    "reason": case["rejected"].get(
                        key,
                        "Supported by the supplied response and evaluation context.",
                    ),
                }
                for key in data["findings"]
            },
        }
    return {
        "findings": [
            {
                "failure_type": kind,
                "severity": severity,
                "evidence": evidence,
                "explanation": explanation,
            }
            for kind, severity, evidence, explanation in case[role]
        ]
    }
