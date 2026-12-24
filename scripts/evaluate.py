"""Inventory a corpus or compare Zerox chunking strategies on a reference dataset."""

import argparse
import asyncio
import hashlib
import json
import os
import sqlite3
from pathlib import Path
from tempfile import mkdtemp

import httpx

from app.documents import load_document
from app.evaluation import (
    METRICS,
    leaders,
    make_judge,
    read_dataset,
    score_answer,
    summarize,
    validate_run,
)
from app.providers import ProviderError, Providers
from app.rag import ChunkOptions, Query, Rag
from app.storage import Storage

ROOT = Path(__file__).resolve().parents[1]
STRATEGIES = ("fixed", "recursive", "semantic")
SUFFIXES = {".txt", ".md", ".markdown", ".html", ".htm", ".pdf"}


class EvaluationProviders(Providers):
    """Reuse successful identical model requests within one comparison."""

    def __init__(self, client):
        super().__init__(client)
        self.responses = {}

    async def post(self, url, data, headers=None):
        key = hashlib.sha256(json.dumps([url, data], sort_keys=True).encode()).digest()
        if key not in self.responses:
            self.responses[key] = await super().post(url, data, headers)
        return self.responses[key]


def load_corpus(path: Path | None, demo: bool) -> list[tuple[str, bytes]]:
    if demo:
        trace = json.loads(
            (ROOT / "docs/phase2-query-trace.json").read_text(encoding="utf-8")
        )
        runbook = ROOT / "examples/incident-runbook.md"
        documents = [(runbook.name, runbook.read_bytes())] + [
            (name, text.encode()) for name, text in trace["corpus"].items()
        ]
    elif path is not None and path.is_dir():
        documents = [
            (file.name, file.read_bytes())
            for file in sorted(path.rglob("*"))
            if file.is_file() and file.suffix.lower() in SUFFIXES
        ]
    elif path is not None and path.is_file():
        uri = path.resolve().as_uri() + "?mode=ro"
        db = sqlite3.connect(uri, uri=True)
        try:
            documents = db.execute("SELECT filename, raw FROM documents").fetchall()
        finally:
            db.close()
    else:
        raise ValueError(
            "Supply a corpus directory, a Zerox SQLite database, or --demo-corpus."
        )
    if not documents:
        raise ValueError("The evaluation corpus is empty.")
    names = [name.casefold() for name, _ in documents]
    if len(names) != len(set(names)):
        raise ValueError(
            "Corpus filenames must be unique so dataset source references are unambiguous."
        )
    return sorted(documents)


def catalog(documents):
    return [
        {
            "source": name,
            "heading": section.heading,
            "page": section.page,
            "excerpt": section.text[:240],
        }
        for name, raw in documents
        for section in load_document(name, raw)
    ]


def print_report(report):
    titles = (
        "Strategy",
        "Correctness",
        "Faithfulness",
        "Retrieval relevance",
        "Citation accuracy",
    )
    print(" | ".join(titles))
    for name, result in report["strategies"].items():
        scores = (result["metrics"][metric] for metric in METRICS)
        print(
            " | ".join(
                [
                    name,
                    *("n/a" if value is None else f"{value:.4f}" for value in scores),
                ]
            )
        )
    print(
        "Metric leaders:",
        ", ".join(
            f"{metric}={'+'.join(names) or 'n/a'}"
            for metric, names in report["leaders"].items()
        ),
    )


async def evaluate(args, documents, cases):
    report = {
        "mode": "pilot" if args.pilot else "golden",
        "dataset": str(args.dataset),
        "reference_authors": sorted({case.author for case in cases if case.author}),
        "dataset_sha256": hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
        "case_count": len(cases),
        "reviewed_count": sum(case.review_status == "reviewed" for case in cases),
        "corpus": [
            {"source": name, "sha256": hashlib.sha256(raw).hexdigest()}
            for name, raw in documents
        ],
        "settings": {
            "judge_model": args.judge,
            "top_k": 5,
            "chunk_size": args.chunk_size,
            "overlap": args.overlap,
            "semantic_threshold": args.semantic_threshold,
        },
        "strategies": {},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    # Use isolated, fresh databases. Persistent Chroma can hold its files open on Windows.
    workspace = Path(mkdtemp(prefix="zerox-chunking-", dir=args.output.parent))
    timeout = httpx.Timeout(
        float(os.getenv("MODEL_TIMEOUT_SECONDS", "300")), connect=15
    )
    async with httpx.AsyncClient(timeout=timeout) as client:
        providers = EvaluationProviders(client)
        for strategy in STRATEGIES:
            path = workspace / strategy
            rag = Rag(
                Storage(path / "zerox.sqlite3"),
                providers,
                path / "chroma",
                fixture=False,
            )
            report["settings"].update(
                embedding_model=rag.embedder.route,
                answer_model=rag.generator,
                citation_judge=rag.answers.judge,
                rerank_model=rag.reranker,
                fusion_weights=rag.fusion_weights.model_dump(),
                retrieval_threshold=rag.answers.settings.retrieval_threshold,
            )
            judge = make_judge(rag, args.judge)
            opts = ChunkOptions(
                strategy=strategy,
                chunk_size=args.chunk_size,
                overlap=args.overlap,
                semantic_threshold=args.semantic_threshold,
            )
            indexed = 0
            for name, raw in documents:
                indexed += (await rag.ingest(name, raw, opts)).indexed_chunks
            print(f"{strategy}: {indexed} indexed chunks", flush=True)
            # Group local inference by model so a one-model Ollama server can
            # release the embedder and generator before loading the evaluator.
            retrieved = []
            for case in cases:
                request = Query(question=case.question)
                retrieved.append(await rag.search(request))
            answers = []
            for case, hits in zip(cases, retrieved, strict=True):
                answers.append(
                    await rag.answer_from_hits(Query(question=case.question), hits)
                )
            rows = []
            for case, hits, answer in zip(cases, retrieved, answers, strict=True):
                rows.append(await score_answer(case, answer, hits, judge))
                with (workspace / "cases.jsonl").open("a", encoding="utf-8") as journal:
                    journal.write(json.dumps({"strategy": strategy, **rows[-1]}) + "\n")
                print(f"  {case.id}: {answer.status}", flush=True)
            report["strategies"][strategy] = {
                "indexed_chunks": indexed,
                **summarize(rows),
            }
    report["leaders"] = leaders(report["strategies"])
    args.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print_report(report)
    print(f"Report: {args.output}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inventory = commands.add_parser(
        "catalog", help="List the corpus section anchors for authoring."
    )
    run = commands.add_parser("run", help="Evaluate all three chunking strategies.")
    for command in (inventory, run):
        corpus = command.add_mutually_exclusive_group(required=True)
        corpus.add_argument(
            "--corpus", type=Path, help="Document directory or Zerox SQLite database."
        )
        corpus.add_argument(
            "--demo-corpus",
            action="store_true",
            help="Use the runbook and synthetic Phase 2 examples.",
        )
    inventory.add_argument("--output", type=Path)
    run.add_argument("--dataset", type=Path, required=True)
    run.add_argument("--judge", default=os.getenv("EVAL_JUDGE_MODEL"))
    run.add_argument("--output", type=Path, default=Path("data/eval-report.json"))
    run.add_argument(
        "--pilot",
        action="store_true",
        help="Allow a small or unreviewed dataset and label the report as a pilot.",
    )
    run.add_argument("--chunk-size", type=int, default=320)
    run.add_argument("--overlap", type=int, default=60)
    run.add_argument("--semantic-threshold", type=float, default=0.65)
    args = parser.parse_args()
    try:
        documents = load_corpus(args.corpus, args.demo_corpus)
        sections = catalog(documents)
        if args.command == "catalog":
            content = json.dumps(sections, ensure_ascii=False, indent=2) + "\n"
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(content, encoding="utf-8")
            else:
                print(content, end="")
            return 0
        cases = read_dataset(args.dataset)
        anchors = {(row["source"], row["heading"], row["page"]) for row in sections}
        validate_run(cases, anchors, pilot=args.pilot)
        if not args.judge:
            raise ValueError(
                "Set --judge or EVAL_JUDGE_MODEL to a configured LLM route."
            )
        print(
            f"{'Pilot' if args.pilot else 'Golden benchmark'}: {len(cases)} cases, {len(documents)} documents",
            flush=True,
        )
        asyncio.run(evaluate(args, documents, cases))
    except (OSError, sqlite3.Error, ValueError, ProviderError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
