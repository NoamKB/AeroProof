"""M5 acceptance run: the real model on a few M4 eval cases, on the local M4 stack.

Creates one run (POST /runs) for the cases' requirements, waits for the worker to post the
findings, then prints each finding next to the case's expected status: labels, quotes kept and
dropped by verification, tool calls are in the Langfuse trace whose id is printed.

Needs the M4 stack (runbook "M4 evaluation dataset") with its worker started from a shell that has
ANTHROPIC_API_KEY (and the Langfuse keys for tracing). Uses the local throwaway reviewer account
and reads the findings with psql inside the stack's db container (no read endpoint before M7).

    uv run --project ai-worker python evals/m5_real_run.py C01 C03 C04
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx2

CASES = Path(__file__).parent / "datasets" / "assessment_cases.json"

FINDINGS_SQL = """
select coalesce(json_agg(json_build_object(
    'run_item_id', f.run_item_id, 'ai_status', f.ai_status, 'obligations', f.obligations,
    'model', f.model, 'prompt_version', f.prompt_version, 'trace_id', f.trace_id,
    'evidence', (select count(*) from evidence e where e.finding_id = f.id)
)), '[]') from findings f where f.run_item_id in ({ids})
"""


def findings(db_container: str, item_ids: list[int]) -> list[dict]:
    sql = FINDINGS_SQL.format(ids=",".join(str(i) for i in item_ids))
    out = subprocess.run(
        ["docker", "exec", db_container, "psql", "-U", "aeroproof", "-d", "aeroproof", "-At",
         "-c", sql],
        check=True, capture_output=True, text=True,
    )  # fmt: skip
    return json.loads(out.stdout)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cases", nargs="+", help="case ids, e.g. C01 C03 C04")
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--db-container", default="aeroproof-m4-db-1")
    parser.add_argument("--timeout", type=int, default=1200, help="seconds to wait for findings")
    args = parser.parse_args()

    all_cases = {case["id"]: case for case in json.loads(CASES.read_text())}
    cases = [all_cases[case_id] for case_id in args.cases]

    client = httpx2.Client(base_url=args.api, timeout=30)
    login = {
        "username": os.environ.get("AEROPROOF_USER", "reviewer"),
        "password": os.environ.get("AEROPROOF_PASSWORD", "aeroproof-dev"),  # local fake account
    }
    token = client.post("/auth/login", json=login).raise_for_status().json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"

    ids_by_ref = {r["ref"]: r["id"] for r in client.get("/requirements").raise_for_status().json()}
    body = {
        "request_text": f"M5 real run: {' '.join(args.cases)}",
        "requirement_ids": [ids_by_ref[case["requirement_ref"]] for case in cases],
    }
    run = client.post("/runs", json=body).raise_for_status().json()
    items = {item["requirement_id"]: item["id"] for item in run["items"]}
    case_by_item = {items[ids_by_ref[c["requirement_ref"]]]: c for c in cases}
    print(f"run {run['id']}: items {sorted(case_by_item)}; waiting for findings...", flush=True)

    started = time.monotonic()
    while True:
        found = findings(args.db_container, list(case_by_item))
        if len(found) == len(case_by_item) or time.monotonic() - started > args.timeout:
            break
        time.sleep(10)
    print(f"{len(found)}/{len(case_by_item)} findings after {time.monotonic() - started:.0f} s\n")

    for finding in sorted(found, key=lambda f: f["run_item_id"]):
        case = case_by_item[finding["run_item_id"]]
        verdict = "OK " if finding["ai_status"] == case["expected_status"] else "DIFF"
        print(f"{verdict} {case['id']} {case['requirement_ref']} ({case['type']}): "
              f"expected {case['expected_status']}, got {finding['ai_status']}")  # fmt: skip
        for obligation in finding["obligations"]:
            dropped = len(obligation.get("dropped_quotes", []))
            print(f"     {obligation['proposed_label']:>12} -> {obligation['label']:<12} "
                  f"quotes {len(obligation['quotes'])} kept, {dropped} dropped; "
                  f"{obligation['text'][:70]}")  # fmt: skip
        print(f"     evidence rows {finding['evidence']}; {finding['model']} "
              f"{finding['prompt_version']}; trace {finding['trace_id']}")  # fmt: skip
    return 0 if len(found) == len(case_by_item) else 1


if __name__ == "__main__":
    sys.exit(main())
