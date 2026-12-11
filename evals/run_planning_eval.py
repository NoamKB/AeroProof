"""M7 planning eval: recall (first) and precision of the planner over the local planning set.

    uv run --project ai-worker python evals/run_planning_eval.py --check      # no model call
    uv run --project ai-worker python evals/run_planning_eval.py              # paid, plan_v2
    PLAN_PROMPT_VERSION=plan_v1 uv run --project ai-worker python evals/run_planning_eval.py

Reads the two local files (never committed, decisions D3/D4): the requirement library
`data/requirements/ifr_library.csv` (headers ref, topic, text) and the requests
`data/planning_requests.json` ([{id, request, expected_refs}]). Runs the worker's own planner
(worker/planning.py) in this process, once per request, with the prompt the PLAN_PROMPT_VERSION
setting names (plan_v2 by default, A27): planning has no retrieval or verification step to share
with the product path, so no stack is needed.

`--check` makes no call: it prints what would be sent (counts, sizes) and the plan job's message
size against the queue limit (M7 D3). The paid run traces into Langfuse's `evaluation` environment
when the Langfuse keys are set, and writes per-request results to
`data/planning_eval_results_<version>.json` (local). Only the aggregate numbers it prints may be
committed: no request text, no requirement reference (owner, 2026-12-11).
"""

import argparse
import csv
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "data" / "requirements" / "ifr_library.csv"
REQUESTS = ROOT / "data" / "planning_requests.json"
QUEUE_LIMIT_BYTES = 1_048_576  # the aeroproof-jobs queue's MaximumMessageSize (AWS, 2026-12-11)
HEBREW = re.compile(r"[֐-׿]")


def load_library(path: Path) -> list[dict]:
    """The rows with ids 1..N in file order (the import's order), language as the API detects it."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    return [
        {
            "id": n,
            "ref": row["ref"].strip(),
            "topic": row["topic"].strip(),
            "text": row["text"].strip(),
            "language": "he" if HEBREW.search(row["text"]) else "en",
        }
        for n, row in enumerate(rows, start=1)
    ]


def plan_message_bytes(library: list[dict], request_text: str) -> int:
    """The size of the plan_run message compliance-api would send (app/aws.py, same encoding)."""
    payload = {"run_id": 1, "request_text": request_text, "library": library}
    body = json.dumps({"job_type": "plan_run", "job_id": "x" * 36, "payload": payload})
    return len(body.encode())


def score(expected: set[str], included: set[str], suggested: set[str]) -> dict:
    """recall and precision count only the included requirements: a suggestion is never assessed
    unless the reviewer ticks it. recall_with_suggestions: what the reviewer at least sees."""
    hits = expected & included
    return {
        "recall": len(hits) / len(expected) if expected else None,
        "precision": len(hits) / len(included) if included else None,
        "recall_with_suggestions": (
            len(expected & (included | suggested)) / len(expected) if expected else None
        ),
        "expected": len(expected),
        "included": len(included),
        "suggested": len(suggested),
        "missed": sorted(expected - included),  # local results file only
    }


def check(library: list[dict], requests: list[dict], version: str) -> None:
    longest = max(requests, key=lambda r: len(r["request"]))["request"]
    size = plan_message_bytes(library, longest)
    he = sum(r["language"] == "he" for r in library)
    print(f"library: {len(library)} requirements ({he} Hebrew), {len(requests)} requests")
    print(f"plan_run message, longest request: {size:,} bytes of {QUEUE_LIMIT_BYTES:,} allowed")
    print(
        "sent per request to Anthropic (and to Langfuse when traced): the planner prompt "
        f"(prompts/{version}.md), the request text, and every library row as "
        "'[id] ref · topic: text'; the model's proposal (ids, include, reasons) comes back"
    )


def run(library: list[dict], requests: list[dict]) -> None:
    # As in the worker container (decisions A23): the SDK's own spans would duplicate each
    # generation in Langfuse and double its tokens and cost
    os.environ.setdefault("ANTHROPIC_OPEN_TELEMETRY", "false")
    from worker.agent.model import chat_model
    from worker.agent.tracing import flush_traces, tracing_handler
    from worker.config import get_settings
    from worker.planning import plan

    settings = get_settings()
    version = settings.plan_prompt_version
    if settings.langfuse_tracing_environment != "evaluation" and tracing_handler():
        raise SystemExit("set LANGFUSE_TRACING_ENVIRONMENT=evaluation before a traced eval run")
    session = f"evaluation-planning-{datetime.now(UTC):%Y%m%d-%H%M%S}"
    by_id = {r["id"]: r["ref"] for r in library}
    results = []
    for request in requests:
        handler = tracing_handler()
        config = {
            "run_name": "plan_eval",
            "callbacks": [handler] if handler else [],
            "metadata": {
                "langfuse_session_id": session,
                "langfuse_tags": [version, settings.chat_model],
                "case": request["id"],
                "prompt_version": version,
            },
        }
        items = plan(chat_model(), request["request"], library, config, version)
        included = {by_id[i["requirement_id"]] for i in items if i["include"]}
        suggested = {by_id[i["requirement_id"]] for i in items if not i["include"]}
        row = {"case": request["id"], **score(set(request["expected_refs"]), included, suggested)}
        results.append(row)
        print(
            f"{row['case']}: recall {row['recall']:.2f} precision "
            f"{row['precision'] if row['precision'] is None else round(row['precision'], 2)} "
            f"({row['included']} included, {row['suggested']} suggested, "
            f"{row['expected']} expected)"
        )
    flush_traces()

    recalls = [r["recall"] for r in results if r["recall"] is not None]
    precisions = [r["precision"] for r in results if r["precision"] is not None]
    summary = {
        "requests": len(results),
        "mean_recall": mean(recalls),
        "requests_with_full_recall": sum(r == 1 for r in recalls),
        "mean_precision": mean(precisions) if precisions else None,
        "mean_recall_with_suggestions": mean(
            r["recall_with_suggestions"] for r in results if r["expected"]
        ),
        "mean_included": mean(r["included"] for r in results),
        "mean_suggested": mean(r["suggested"] for r in results),
        "model": settings.chat_model,
        "prompt_version": version,
        "langfuse_session": session,
    }
    path = ROOT / "data" / f"planning_eval_results_{version}.json"
    path.write_text(json.dumps({"summary": summary, "requests": results}, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"per-request results (local, not committed): {path}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="no model call; sizes and content")
    args = parser.parse_args()
    library = load_library(LIBRARY)
    requests = json.loads(REQUESTS.read_text(encoding="utf-8"))
    sys.path.insert(0, str(ROOT / "ai-worker"))
    from worker.config import get_settings

    if args.check:
        check(library, requests, get_settings().plan_prompt_version)
    else:
        run(library, requests)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
