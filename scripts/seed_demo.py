"""Index the sample runbook and synthetic cache documents through the Zerox API."""

import argparse
import hashlib
import json
import os
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def seed(base_url: str):
    token = os.getenv("API_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    runbook = ROOT / "examples/incident-runbook.md"
    trace = json.loads(
        (ROOT / "docs/phase2-query-trace.json").read_text(encoding="utf-8")
    )
    documents = [(runbook.name, runbook.read_bytes())]
    documents.extend(
        (name, content.encode()) for name, content in trace["corpus"].items()
    )
    with httpx.Client(
        base_url=base_url.rstrip("/"), headers=headers, timeout=300
    ) as client:
        listed = client.get("/v1/documents")
        listed.raise_for_status()
        existing = {doc["document_id"] for doc in listed.json()}
        for name, raw in documents:
            document_id = hashlib.sha256(name.encode() + b"\0" + raw).hexdigest()
            if document_id in existing:
                print(f"{name}: already seeded", flush=True)
                continue
            response = client.post("/v1/ingest", files={"file": (name, raw)})
            response.raise_for_status()
            print(
                f"{name}: {response.json()['indexed_chunks']} indexed chunks",
                flush=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    seed(parser.parse_args().url)
