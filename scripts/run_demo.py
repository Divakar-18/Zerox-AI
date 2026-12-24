"""Run the four portfolio cases through the API and optionally capture verdict cards."""

import argparse
import json
import os
from contextlib import ExitStack
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from fastapi.testclient import TestClient

from app.demo_cases import CASES
from app.main import create_app

STYLE = """
* { box-sizing: border-box; }
body { margin: 0; background: #eff2f7; color: #172638; font: 16px/1.55 'Segoe UI', sans-serif; }
main { max-width: 1000px; margin: 36px auto; background: #fff; border-radius: 18px;
       box-shadow: 0 12px 54px #17263816; overflow: hidden; }
header { background: #142637; color: #f5faff; padding: 32px 42px; }
header p { color: #b8d0e4; margin: 0; }
h1 { font-size: 38px; letter-spacing: -1.1px; line-height: 1.12; margin: 12px 0; }
h2 { font-size: 20px; margin: 0 0 10px; }
h3 { font-size: 16px; margin: 0; text-transform: capitalize; }
.content { padding: 28px 42px 34px; }
.status { display: inline-block; border-radius: 100px; color: #162d43; background: #e0efff;
          padding: 4px 13px; font-weight: 700; text-transform: uppercase; font-size: 13px; }
.fail { color: #952244; background: #ffecf0; }
.revise { color: #7b4510; background: #fff0d7; }
.pass { color: #156347; background: #e4f8ee; }
.context { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 24px; }
.context section { background: #f4f7fa; padding: 14px 17px; border-radius: 9px; }
.context p, .summary p, .reports p { margin: 3px 0 0; }
.summary { padding: 14px 0 24px; }
.reports { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; }
.reports section { border: 1px solid #dbe3eb; border-radius: 9px; padding: 14px; overflow-wrap: anywhere; }
small, .muted { color: #526579; }
.reports ul { margin: 10px 0 0; padding-left: 16px; }
.reports li + li { margin-top: 11px; }
footer { padding: 14px 42px; background: #f4f7fa; color: #526579; overflow-wrap: anywhere; }
"""


def verdict_page(case, verdict):
    e = escape
    decisions = {item["finding_id"]: item for item in verdict["decisions"]}
    reports = []
    for critic in verdict["critics"]:
        findings = []
        for index, issue in enumerate(critic["findings"], start=1):
            decision = decisions[f"{critic['critic']}:{index}"]
            disposition = "Upheld" if decision["upheld"] else "Overruled"
            label = e(issue["failure_type"].replace("_", " ").capitalize())
            findings.append(
                f"<li><strong>{label}</strong><br><small>{disposition} / {e(issue['severity'])}</small>"
                f"<p>{e(issue['explanation'])}</p></li>"
            )
        body = (
            "<ul>" + "".join(findings) + "</ul>"
            if findings
            else '<p class="muted">No findings</p>'
        )
        reports.append(
            f"<section><h3>{e(critic['critic'])}</h3><small>{e(critic['model'])}</small>{body}</section>"
        )
    status = e(verdict["status"])
    baseline = verdict["baseline"]
    baseline_labels = sorted(
        {item["failure_type"].replace("_", " ") for item in baseline["findings"]}
    )
    baseline_summary = ", ".join(baseline_labels) if baseline_labels else "No findings"
    mode = (
        "Fixture run with scripted model responses"
        if verdict["mode"] == "fixture"
        else "Live model run"
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<title>{e(case["title"])} | Zerox</title><style>{STYLE}</style><body><main>
<header><p>Zerox / Arbitration verdict</p><h1>{e(case["title"])}</h1>
<span class="status {status}">{status}</span><p>{mode}</p></header>
<div class="content">
<div class="context"><section><h3>Original prompt</h3><p>{e(verdict["prompt"] or "")}</p></section>
<section><h3>Response under review</h3><p>{e(verdict["output"])}</p></section></div>
<section class="summary"><h2>Adjudication</h2><small>{e(verdict["adjudicator"])}</small>
<p>{e(verdict["summary"])}</p></section>
<h2>Critic findings</h2><div class="reports">{"".join(reports)}</div>
</div><footer><strong>Standalone review</strong> {e(baseline_summary)}<br>Verdict {e(verdict["id"])}</footer>
</main></body></html>"""


def run(args):
    results = []
    with ExitStack() as resources:
        if args.base_url:
            token = os.getenv("API_TOKEN")
            headers = {"Authorization": f"Bearer {token}"} if token else None
            client = resources.enter_context(
                httpx.Client(base_url=args.base_url, timeout=1800, headers=headers)
            )
        else:
            directory = resources.enter_context(TemporaryDirectory())
            client = resources.enter_context(
                TestClient(create_app(Path(directory), fixture=True))
            )

        for case in CASES:
            print(f"{case['slug']}: evaluating", flush=True)
            response = client.post(
                "/v1/arbitrate",
                json={
                    "prompt": case["prompt"],
                    "output": case["output"],
                    "compare_baseline": True,
                },
            )
            if response.is_error:
                print(
                    f"{case['slug']}: {response.status_code} {response.text}",
                    flush=True,
                )
                continue
            verdict = response.json()
            stored = client.get(f"/v1/arbitrations/{verdict['id']}")
            stored.raise_for_status()
            if stored.json() != verdict:
                raise RuntimeError("The stored verdict differs from the API response.")
            results.append((case, verdict))
            args.output.mkdir(parents=True, exist_ok=True)
            output = {
                "case": case["slug"],
                "expected": case["expected"],
                "verdict": verdict,
            }
            (args.output / f"{case['slug']}.json").write_text(
                json.dumps(output, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            print(
                f"{case['slug']}: {verdict['status']} (expected {case['expected']}; {verdict['mode']})",
                flush=True,
            )

        if results:
            analytics = client.get("/v1/analytics")
            analytics.raise_for_status()
            (args.output / "analytics.json").write_text(
                json.dumps(analytics.json(), indent=2) + "\n",
                encoding="utf-8",
            )

    if args.screenshots and results:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            launch = {"headless": True}
            if args.browser:
                launch["executable_path"] = args.browser
            browser = playwright.chromium.launch(**launch)
            page = browser.new_page(
                viewport={"width": 1100, "height": 840}, device_scale_factor=1
            )
            for case, verdict in results:
                page.set_content(verdict_page(case, verdict))
                page.screenshot(
                    path=args.output / f"{case['slug']}.png", full_page=True
                )
            browser.close()
    return 0 if len(results) == len(CASES) else 1


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--base-url", help="Running API URL. Uses an in-process fixture API if omitted."
    )
    cli.add_argument("--output", type=Path, default=Path("data/demo"))
    cli.add_argument("--screenshots", action="store_true")
    cli.add_argument(
        "--browser", help="Optional installed Chromium or Edge executable."
    )
    raise SystemExit(run(cli.parse_args()))
