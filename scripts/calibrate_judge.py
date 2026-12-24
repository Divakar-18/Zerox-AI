"""Check the evaluation judge before comparing chunking strategies."""

import argparse
import asyncio
import json
import os
from pathlib import Path

import httpx

from app.answers import AnswerSettings, GroundedAnswers
from app.evaluation import CORRECTNESS_RUBRIC, read_dataset, score_correctness
from app.providers import ProviderError, Providers


async def calibrate(model, output):
    historical = json.loads(Path("evaluation/judge-recheck.json").read_text())
    controls = [(c["id"], c["payload"], 2) for c in historical["cases"]]
    wrong = dict(controls[0][1], answer="The first update is due within 90 minutes.")
    controls.append(("wrong-deadline", wrong, 0))
    cases = {c.id: c for c in read_dataset(Path("evaluation/pilot.jsonl"))}
    cases.update(
        {c.id: c for c in read_dataset(Path("evaluation/ai-source-checked.jsonl"))}
    )
    cases["wrong-deadline"] = cases["pilot-lookup"]
    for name, base, candidate, expected in [
        (
            "missing-recovery-value",
            "pilot-multihop",
            "The error maps to the Cache Platform queue.",
            1,
        ),
        (
            "contradictory-owner",
            "seed-03",
            "The communications lead owns incident escalation.",
            0,
        ),
    ]:
        case = cases[base]
        cases[name] = case
        controls.append(
            (
                name,
                {
                    "question": case.question,
                    "reference_answer": case.expected_answer,
                    "expected_behavior": case.expected_behavior,
                    "answer": candidate,
                    "status": "answered",
                },
                expected,
            )
        )
    requests = []
    rows = []
    raw_outputs = []

    async def capture(response):
        await response.aread()
        requests.append(json.loads(response.request.content))
        raw_outputs.append(response.text)

    async with httpx.AsyncClient(
        timeout=300, event_hooks={"response": [capture]}
    ) as client:
        judge = GroundedAnswers(
            Providers(client), model, model, AnswerSettings(), fixture=False
        )
        for name, payload, expected in controls:
            requests.clear()
            raw_outputs.clear()
            try:
                case = cases[name]
                result = await score_correctness(
                    case, payload["answer"], payload["status"], judge
                )
                score = result["correctness"]
                outcome = dict(**result, rating=None if score is None else score * 2)
            except ProviderError as exc:
                outcome = {"rating": None, "error": str(exc)}
            rows.append(
                dict(
                    id=name,
                    payload=payload,
                    expected=expected,
                    requests=requests.copy(),
                    raw_outputs=raw_outputs.copy(),
                    **outcome,
                )
            )
    passed = all(row["rating"] == row["expected"] for row in rows)
    report = {
        "model": model,
        "options": {
            "temperature": 0,
            "num_ctx": int(os.getenv("OLLAMA_NUM_CTX", "16384")),
            "num_predict": int(os.getenv("OLLAMA_NUM_PREDICT", "4096")),
        },
        "rubric": CORRECTNESS_RUBRIC,
        "passed": passed,
        "controls": rows,
    }
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return passed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--judge", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    raise SystemExit(0 if asyncio.run(calibrate(args.judge, args.output)) else 1)
