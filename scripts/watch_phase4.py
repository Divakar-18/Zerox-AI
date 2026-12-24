"""Run the full local benchmark when a saved RAG input changes."""

import argparse
import hashlib
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data/phase4-on-change"
DATASET = "evaluation/ai-source-checked.jsonl"
METRICS = {"correctness", "faithfulness", "retrieval_relevance", "citation_accuracy"}
INPUTS = (
    "app/**/*.py",
    "examples/**/*",
    "requirements.txt",
    ".env",
    ".env.example",
    "Dockerfile",
    "docker-compose.yml",
    "scripts/*phase4*",
    "scripts/evaluate.py",
    "scripts/calibrate_judge.py",
    "docs/phase2-query-trace.json",
    DATASET,
    "evaluation/pilot.jsonl",
    "evaluation/judge-recheck.json",
)


def snapshot():
    return {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for pattern in INPUTS
        for path in ROOT.glob(pattern)
        if path.is_file() and "__pycache__" not in path.parts
    }


def verify(report, dataset_hash):
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["dataset_sha256"] == dataset_hash
    assert data["case_count"] == 52 and data["reviewed_count"] == 0
    assert set(data["strategies"]) == {"fixed", "recursive", "semantic"}
    expected = {
        json.loads(line)["id"]
        for line in (ROOT / DATASET).read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    for strategy, row in data["strategies"].items():
        cases = row["cases"]
        assert len(cases) == 52 and {case["id"] for case in cases} == expected, strategy
        assert set(row["metrics"]) == set(row["denominators"]) == METRICS, strategy
        assert all(row["metrics"][metric] is not None for metric in METRICS), strategy
        assert all("correctness_error" not in case for case in cases), strategy
    return sum(len(row["cases"]) for row in data["strategies"].values())


def run(changed, baseline, ollama_url):
    folder = OUTPUT / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder.mkdir(parents=True)
    report = folder / "report.json"
    command = [
        "pwsh.exe",
        "-NoProfile",
        "-File",
        str(ROOT / "scripts/phase4-local.ps1"),
        "-OllamaUrl",
        ollama_url,
        "-Controls",
        str(folder / "controls.json"),
        "-Output",
        str(report),
    ]
    event = {
        "changed": changed,
        "input_hashes": baseline,
        "command": command,
        "status": "running",
    }
    event_path = folder / "trigger.json"

    def save():
        event_path.write_text(json.dumps(event, indent=2) + "\n", encoding="utf-8")

    save()
    print(f"Triggered by {', '.join(changed)}. Artifacts in {folder}", flush=True)
    try:
        with (folder / "run.log").open("wb") as log:
            subprocess.run(
                command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True
            )
        event["evaluations"] = verify(report, baseline[str(Path(DATASET))])
        if snapshot() != baseline:
            raise ValueError("Benchmark inputs changed during this run.")
        event["status"] = "passed"
    except (
        OSError,
        AssertionError,
        ValueError,
        KeyError,
        subprocess.CalledProcessError,
    ) as exc:
        event.update(status="failed", error=f"{type(exc).__name__}: {exc}")
    finally:
        save()
    print(f"{event['status']}: {event_path}", flush=True)
    return event["status"] == "passed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11439")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Exit after one real input change and its evaluation.",
    )
    args = parser.parse_args()
    baseline = snapshot()
    print("Watching benchmark inputs for saves.", flush=True)
    while True:
        time.sleep(1)
        current = snapshot()
        if current == baseline:
            continue
        # Wait for the editor to finish writing and group nearby saves.
        time.sleep(2)
        if current != snapshot():
            continue
        changed = sorted(
            key
            for key in baseline.keys() | current.keys()
            if baseline.get(key) != current.get(key)
        )
        passed = run(changed, current, args.ollama_url)
        if args.once:
            return 0 if passed else 1
        baseline = current


if __name__ == "__main__":
    raise SystemExit(main())
