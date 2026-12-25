"""Verify a seeded Zerox API and the dashboard that fronts it."""

import argparse
import os

import httpx

QUESTION = "How soon after declaring a P1 must the first customer status update go out?"
ANSWER_WAIT_SECONDS = 600


def smoke(api_url, dashboard_url, browser):
    token = os.getenv("API_TOKEN", "")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with httpx.Client(base_url=api_url, headers=headers, timeout=ANSWER_WAIT_SECONDS) as api:
        schema = api.get("/openapi.json")
        schema.raise_for_status()
        for method, path in [
            ("post", "/v1/ask"),
            ("get", "/v1/documents"),
            ("post", "/v1/ingest"),
        ]:
            assert method in schema.json()["paths"][path]
        print("OpenAPI: POST /v1/ask, GET /v1/documents, POST /v1/ingest", flush=True)
        corpus = api.get("/v1/documents")
        corpus.raise_for_status()
        documents = corpus.json()
        assert len(documents) == 13
        assert all(item["indexed_chunks"] >= 1 for item in documents)
        response = api.post("/v1/ask", json={"question": QUESTION})
        response.raise_for_status()
        answer = response.json()
        assert answer["status"] == "answered" and "15 minutes" in answer["answer"], (
            answer
        )
        assert (
            answer["citations"]
            and answer["citations"][0]["source"] == "incident-runbook.md"
        )
        print(f"API: {len(documents)} documents, verified 15-minute answer", flush=True)
    smoke_dashboard(dashboard_url, browser)


def smoke_dashboard(dashboard_url, browser):
    from playwright.sync_api import sync_playwright

    token = os.getenv("API_TOKEN", "")
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch(executable_path=browser)
        try:
            page = instance.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(dashboard_url, wait_until="networkidle")
            if token:
                page.get_by_text("API access token", exact=True).click()
                page.get_by_label("Bearer token").fill(token)
                page.get_by_role("button", name="Apply token").click()
            page.get_by_text("13 documents", exact=True).wait_for()
            page.get_by_label("Question", exact=True).fill(QUESTION)
            with page.expect_response(
                lambda response: (
                    response.url.endswith("/v1/ask/compare")
                    and response.request.method == "POST"
                ),
                timeout=ANSWER_WAIT_SECONDS * 1000,
            ) as comparison:
                page.get_by_role("button", name="Ask and compare").click()
            response = comparison.value
            assert response.ok, (
                f"Dashboard comparison returned HTTP {response.status}: {response.text()}"
            )
            result = response.json()
            hybrid, dense = result["hybrid"], result["dense_only"]
            assert len(hybrid) == len(dense) == 5
            assert [hit["dense_rank"] for hit in dense] == list(range(1, 6))
            assert all(hit["sparse_rank"] is None and hit["rerank_score"] is None for hit in dense)
            assert [hit["score"] for hit in dense] == sorted(
                (hit["score"] for hit in dense), reverse=True
            )
            citations = result["answer"]["citations"]
            assert citations
            for citation in citations:
                hit = hybrid[citation["label"] - 1]
                assert citation["chunk_id"] == hit["chunk_id"]
                assert citation["quote"] in hit["text"]
            print(
                "Comparison: five cosine-ranked dense hits, five hybrid hits, matching citation targets",
                flush=True,
            )
            page.get_by_role("heading", name="Hybrid", exact=True).wait_for()
            assert page.locator(".ranking ol li").count() == 10
            assert page.locator("meter").count() == 4
            citation_link = page.get_by_role("link", name="View citation 1")
            citation_link.click()
            assert page.locator("#source-1:target").count() == 1
            assert "15 minutes" in page.locator("#source-1 blockquote").inner_text()
            assert not errors, errors
            print(
                "Dashboard: corpus, question, two rankings, four confidence meters, and clickable citation verified"
            )
        finally:
            instance.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--dashboard", default="http://127.0.0.1:8080")
    parser.add_argument("--browser", help="Optional Chromium or Edge executable")
    parser.add_argument(
        "--browser-only", action="store_true", help="Rerun just the dashboard check."
    )
    args = parser.parse_args()
    if args.browser_only:
        smoke_dashboard(args.dashboard, args.browser)
    else:
        smoke(args.api, args.dashboard, args.browser)
