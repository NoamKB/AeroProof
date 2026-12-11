"""M6 evaluation harness: Simple RAG baseline, agent + prompt V1, agent + prompt V2 (spec §9).

Every configuration runs through the product's own path (decisions A24): one run (POST /runs) with
all 15 eval requirements → one SQS job each → the worker (its ASSESS_PROMPT_VERSION picks the
configuration) → POST finding, where compliance-api verifies the quotes and derives the status.
So model, retrieval, output schema, quote verification and status rules are the same code for
all three; only the assessment step differs.

    setup   import the M4 requirements and upload the 3 synthetic manuals; wait until ready
    run     assess every case with the configuration the worker runs; fetch each trace's latency,
            cost and calls from Langfuse; score the traces; write evals/results/m6_<config>.json
    report  evals/results/m6_*.json → evals/results/m6_results.md

Runs on the local eval stack (`-p aeroproof-m6`, real embeddings; runbook §6 "M6 evaluation")
from a shell with the Langfuse keys:

    uv run --project ai-worker python evals/run_eval.py setup --manuals /tmp/aeroproof-m4
    uv run --project ai-worker python evals/run_eval.py run --config assess_v1
    uv run --project ai-worker python evals/run_eval.py report

Findings are read with psql inside the stack's db container (no read endpoint before M7), like
evals/m5_real_run.py. No manual text is written to the results: statuses, section paths, counts.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
from langfuse import Langfuse
from metrics import CASE_TYPES, STATUSES, case_row, summarize

EVALS = Path(__file__).parent
CASES = EVALS / "datasets" / "assessment_cases.json"
REQUIREMENTS = EVALS / "datasets" / "requirements_m4.csv"
RESULTS = EVALS / "results"
CONFIGS = ["baseline_v1", "assess_v1", "baseline_v2", "assess_v2"]  # report order
MANUALS = [("OM-A", "m4-om-a.docx"), ("OM-C", "m4-om-c.docx"), ("OM-D", "m4-om-d.docx")]
TOOLS = {"search", "read_section", "follow_reference"}
SDK_SPAN = "anthropic.messages.create"  # must not appear: it doubled every model call (A23)

# Per finding: status, prompt version, trace, the stored obligations (kept and dropped quotes),
# and every section a kept quote's chunk contains, as "<manual> <path>"
FINDINGS_SQL = """
select coalesce(json_agg(json_build_object(
    'run_item_id', f.run_item_id, 'ai_status', f.ai_status, 'obligations', f.obligations,
    'model', f.model, 'prompt_version', f.prompt_version, 'trace_id', f.trace_id,
    'cited', (select coalesce(json_agg(distinct d.doc_type || ' ' || p), '[]')
              from evidence e join chunks c on c.id = e.chunk_id
              join documents d on d.id = c.document_id, unnest(c.paths) p
              where e.finding_id = f.id)
)), '[]') from findings f where f.run_item_id in ({ids})
"""


def docker(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True)


def container_env(container: str, name: str) -> str | None:
    """One named, non-secret variable of a running container (None when unset)."""
    out = docker("exec", container, "printenv", name)
    return out.stdout.strip() if out.returncode == 0 else None


def findings(db_container: str, item_ids: list[int]) -> list[dict]:
    sql = FINDINGS_SQL.format(ids=",".join(str(i) for i in item_ids))
    out = docker(
        "exec", db_container, "psql", "-U", "aeroproof", "-d", "aeroproof", "-At", "-c", sql
    )
    if out.returncode != 0:
        raise SystemExit(f"psql failed: {out.stderr.strip()}")
    return json.loads(out.stdout)


def api_client(base_url: str) -> httpx2.Client:
    client = httpx2.Client(base_url=base_url, timeout=60)
    login = {
        "username": os.environ.get("AEROPROOF_USER", "reviewer"),
        "password": os.environ.get("AEROPROOF_PASSWORD", "aeroproof-dev"),  # local fake account
    }
    token = client.post("/auth/login", json=login).raise_for_status().json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return client


def langfuse() -> Langfuse:
    for name in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        if not os.environ.get(name):
            raise SystemExit(f"{name} is not set (runbook §6: read -s ... ; export ...)")
    return Langfuse(
        public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
        secret_key=os.environ["LANGFUSE_SECRET_KEY"],
        base_url=langfuse_host(),
        environment="evaluation",
    )


def langfuse_host() -> str:
    return os.environ.get("LANGFUSE_HOST", "https://cloud.langfuse.com").rstrip("/")


# --- setup -------------------------------------------------------------------------------------


def setup(args) -> int:
    api_container = f"{args.stack}-compliance-api-1"
    if container_env(api_container, "EMBEDDINGS_FAKE") != "false":
        raise SystemExit(
            f"{api_container} runs fake embeddings; start it with EMBEDDINGS_FAKE=false"
        )
    client = api_client(args.api)

    with REQUIREMENTS.open("rb") as f:
        result = client.post("/requirements/import", files={"file": (REQUIREMENTS.name, f)})
    print(f"requirements: {result.raise_for_status().json()}")

    for doc_type, name in MANUALS:
        with (Path(args.manuals) / name).open("rb") as f:
            files = {"file": (name, f)}
            response = client.post("/documents", files=files, data={"doc_type": doc_type})
        if response.status_code == 409:  # the same file is already there
            print(f"{doc_type}: already uploaded")
            continue
        print(f"{doc_type}: {response.raise_for_status().json()['status']}")

    for _ in range(60):
        documents = client.get("/documents").raise_for_status().json()
        statuses = {d["doc_type"]: d["status"] for d in documents}
        if all(statuses.get(doc_type) in ("ready", "failed") for doc_type, _ in MANUALS):
            break
        time.sleep(2)
    print(f"documents: {statuses}")
    return 0 if all(statuses.get(doc_type) == "ready" for doc_type, _ in MANUALS) else 1


# --- run ---------------------------------------------------------------------------------------


def preflight(stack: str, config: str) -> None:
    """Check the stack runs what this configuration needs before any token is spent."""
    worker, api = f"{stack}-ai-worker-1", f"{stack}-compliance-api-1"
    expected = [
        (worker, "ASSESS_PROMPT_VERSION", config),
        (worker, "LANGFUSE_TRACING_ENVIRONMENT", "evaluation"),
        (worker, "ANTHROPIC_OPEN_TELEMETRY", "false"),
        (api, "EMBEDDINGS_FAKE", "false"),
    ]
    wrong = [
        f"{container} {name}={container_env(container, name)!r} (expected {value!r})"
        for container, name, value in expected
        if container_env(container, name) != value
    ]
    if wrong:
        raise SystemExit("stack not ready for this run (runbook §6 M6):\n  " + "\n  ".join(wrong))


def trace_numbers(client: Langfuse, trace_id: str, since: datetime, timeout: int) -> dict:
    """Latency, cost and calls of one trace, from its observations, once Langfuse has them all:
    the root ended and every generation priced."""
    started = time.monotonic()
    while True:
        rows = client.api.observations.get_many(
            trace_id=trace_id, fields="core,basic,usage", limit=200, from_start_time=since
        ).data
        root = next((o for o in rows if o.parent_observation_id is None), None)
        generations = [o for o in rows if o.type == "GENERATION"]
        complete = (
            root
            and root.end_time
            and generations
            and all(g.total_cost is not None for g in generations)
        )
        if complete or time.monotonic() - started > timeout:
            break
        time.sleep(10)
    if not complete:
        raise SystemExit(f"trace {trace_id} not complete in Langfuse after {timeout} s")
    usage = [g.usage_details or {} for g in generations]
    return {
        "latency_s": round((root.end_time - root.start_time).total_seconds(), 1),
        "cost_usd": round(sum(g.total_cost for g in generations), 4),
        "model_calls": len(generations),
        "tool_calls": sum(1 for o in rows if o.name in TOOLS),
        "input_tokens": sum(u.get("input", 0) for u in usage),
        "output_tokens": sum(u.get("output", 0) for u in usage),
        "sdk_spans": sum(1 for o in rows if o.name == SDK_SPAN),
        "project_id": root.project_id,
    }


def score(client: Langfuse, row: dict, config: str) -> None:
    """The case's metrics on its trace, to filter and compare in Langfuse."""
    common = {"trace_id": row["trace_id"], "environment": "evaluation"}
    comment = f"{row['case']} {config}: expected {row['expected_status']}, got {row['status']}"
    client.create_score(
        name="status_correct", value=1 if row["correct"] else 0, data_type="BOOLEAN",
        comment=comment, **common,
    )  # fmt: skip
    if row["evidence_completeness"] is not None:
        client.create_score(
            name="evidence_completeness", value=row["evidence_completeness"], **common
        )
    proposed = row["quotes_kept"] + row["quotes_dropped"]
    if proposed:
        client.create_score(
            name="quote_verification_rate", value=row["quotes_kept"] / proposed, **common
        )


def run(args) -> int:
    preflight(args.stack, args.config)
    lf = langfuse()
    all_cases = json.loads(CASES.read_text())
    cases = [c for c in all_cases if not args.cases or c["id"] in args.cases]
    client = api_client(args.api)

    ids_by_ref = {r["ref"]: r["id"] for r in client.get("/requirements").raise_for_status().json()}
    since = datetime.now(UTC) - timedelta(minutes=1)
    body = {
        "request_text": f"M6 eval {args.config}",
        "requirement_ids": [ids_by_ref[c["requirement_ref"]] for c in cases],
    }
    created = client.post("/runs", json=body).raise_for_status().json()
    items = {item["requirement_id"]: item["id"] for item in created["items"]}
    case_by_item = {items[ids_by_ref[c["requirement_ref"]]]: c for c in cases}
    print(f"run {created['id']} ({args.config}): {len(cases)} cases; waiting for findings...")

    started = time.monotonic()
    while True:
        found = findings(f"{args.stack}-db-1", list(case_by_item))
        if len(found) == len(case_by_item) or time.monotonic() - started > args.timeout:
            break
        time.sleep(10)
    print(f"{len(found)}/{len(case_by_item)} findings after {time.monotonic() - started:.0f} s")
    if len(found) != len(case_by_item):
        missing = sorted(c["id"] for i, c in case_by_item.items()
                         if i not in {f["run_item_id"] for f in found})  # fmt: skip
        raise SystemExit(f"no finding for {missing}: see the worker log (job failed?)")
    if wrong := {f["prompt_version"] for f in found} - {args.config}:
        raise SystemExit(f"findings from {wrong}, not {args.config}: the worker changed mid-run")

    rows = []
    for finding in sorted(found, key=lambda f: case_by_item[f["run_item_id"]]["id"]):
        case = case_by_item[finding["run_item_id"]]
        trace = trace_numbers(lf, finding["trace_id"], since, args.trace_timeout)
        rows.append(case_row(case, finding, trace))
        row = rows[-1]
        print(f"{'OK  ' if row['correct'] else 'DIFF'} {case['id']} {case['type']:<23} "
              f"expected {case['expected_status']:<22} got {row['status']:<22} "
              f"evidence {row['evidence_completeness']} quotes {row['quotes_kept']}/"
              f"{row['quotes_kept'] + row['quotes_dropped']} {row['latency_s']} s "
              f"${row['cost_usd']}")  # fmt: skip
        score(lf, row, args.config)
    lf.flush()

    project_id = rows[0].pop("project_id")
    for row in rows[1:]:
        row.pop("project_id")
    session = f"evaluation-run-{created['id']}"
    result = {
        "config": args.config,
        "model": found[0]["model"],
        "run_id": created["id"],
        "date": datetime.now(UTC).date().isoformat(),
        "langfuse_session": session,
        "langfuse_url": f"{langfuse_host()}/project/{project_id}/sessions/{session}",
        "summary": summarize(rows),
        "cases": rows,
    }
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"m6_{args.config}.json"
    out.write_text(json.dumps(result, indent=2) + "\n")
    s = result["summary"]
    print(f"\n{args.config}: {s['correct']}/{s['cases']} correct, evidence "
          f"{pct(s['evidence_completeness'])}, quotes {s['quotes_kept']}/{s['quotes_proposed']}, "
          f"{s['mean_latency_s']:.1f} s, ${s['mean_cost_usd']:.3f} per case → {out}")  # fmt: skip
    if sdk := sum(r["sdk_spans"] for r in rows):
        print(f"WARNING: {sdk} {SDK_SPAN} spans: model calls are traced twice (A23)")
    return 0


# --- report ------------------------------------------------------------------------------------


def pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def table_row(*cells: str) -> str:
    return "| " + " | ".join(cells) + " |"


def cases(ids: list[str]) -> str:
    return f"{len(ids)} ({', '.join(ids)})" if ids else "0"


def words(value: str) -> str:
    return value.replace("_", " ")


def report(args) -> int:
    paths = [RESULTS / f"m6_{config}.json" for config in CONFIGS]
    results = [json.loads(p.read_text()) for p in paths if p.exists()]
    if not results:
        raise SystemExit(f"no results in {RESULTS}; run first")
    names = [r["config"] for r in results]
    # Recomputed from the stored rows, so results written before a metric was added get it too
    summaries = [summarize(r["cases"]) for r in results]

    def metric(label: str, cell) -> str:
        return table_row(label, *(cell(s) for s in summaries))

    lines = [
        "# M6 results: Simple RAG baseline vs agent, prompts V1 and V2",
        "",
        f"Generated by `evals/run_eval.py report` from `evals/results/m6_*.json`. Model "
        f"`{results[0]['model']}`; the 15 synthetic cases of the M4 dataset; one run per "
        "configuration. With 15 cases, a difference of one case is within run-to-run variation.",
        "",
        "## Summary",
        "",
        table_row("Metric", *names),
        "|---|" + "---|" * len(names),
        metric("Status accuracy", lambda s: f"{s['correct']}/{s['cases']} ({pct(s['accuracy'])})"),
        *[
            metric(
                f"— {words(t)}",
                lambda s, t=t: f"{s['by_type'][t]['correct']}/{s['by_type'][t]['total']}",
            )  # fmt: skip
            for t in CASE_TYPES
        ],
        metric("False claims of full compliance", lambda s: cases(s["false_full_compliance"])),
        metric("Cases with missed evidence", lambda s: cases(s["missed_evidence"])),
        metric("Evidence completeness (mean)", lambda s: pct(s["evidence_completeness"])),
        metric(
            "Quote-verification rate",
            lambda s: (
                f"{pct(s['quote_verification_rate'])} ({s['quotes_kept']}/{s['quotes_proposed']})"
            ),
        ),
        metric(
            "Latency per case, mean (max)",
            lambda s: f"{s['mean_latency_s']:.1f} s ({s['max_latency_s']:.1f} s)",
        ),
        metric("Cost per case, mean (estimate)", lambda s: f"${s['mean_cost_usd']:.3f}"),
        metric("Cost, all cases (estimate)", lambda s: f"${s['total_cost_usd']:.2f}"),
        metric(
            "Model calls / tool calls per case",
            lambda s: f"{s['mean_model_calls']:.1f} / {s['mean_tool_calls']:.1f}",
        ),
        "",
        "Latency is the assessment's own trace duration (no SQS queue time). Costs are Langfuse "
        "estimates (tokens × Langfuse's model price), not Anthropic billing. Evidence "
        "completeness leaves out the 3 no-evidence cases. A false claim of full compliance is a "
        "derived `covered` where the expected status is not (the reviewer is wrongly reassured); "
        "missed evidence is a case that does not cite all its expected sections (more review "
        "work).",
        "",
        "## Per case (derived status · evidence completeness; ✓ = expected status)",
        "",
        table_row("Case", "Type", "Expected", *names),
        "|---|---|---|" + "---|" * len(names),
    ]
    by_case = [{row["case"]: row for row in r["cases"]} for r in results]
    for case_id in sorted(set().union(*by_case)):
        first = next(rows[case_id] for rows in by_case if case_id in rows)
        cells = []
        for rows in by_case:
            row = rows.get(case_id)
            if row is None:
                cells.append("—")
                continue
            mark = "✓" if row["correct"] else "✗"
            cells.append(f"{mark} {words(row['status'])} · {pct(row['evidence_completeness'])}")
        lines.append(
            table_row(case_id, words(first["type"]), words(first["expected_status"]), *cells)
        )

    lines += ["", "## Confusion matrices (rows: expected, columns: derived)", ""]
    short = {"covered": "covered", "partial": "partial", "possibly_non_compliant": "PNC",
             "no_evidence_found": "none"}  # fmt: skip
    for r in results:
        confusion = r["summary"]["confusion"]
        lines += [f"**{r['config']}**", "", table_row("", *(short[d] for d in STATUSES)),
                  "|---|" + "---|" * len(STATUSES)]  # fmt: skip
        for expected in STATUSES:
            counts = (str(confusion[expected][d]) for d in STATUSES)
            lines.append(table_row(short[expected], *counts))
        lines.append("")

    lines += ["## Langfuse (environment `evaluation`)", ""]
    for r in results:
        lines.append(
            f"- {r['config']}: run {r['run_id']}, session "
            f"[`{r['langfuse_session']}`]({r['langfuse_url']}), {r['date']}"
        )
    out = RESULTS / "m6_results.md"
    out.write_text("\n".join(lines) + "\n")
    print(f"written: {out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--stack", default="aeroproof-m6", help="docker compose project name")
    commands = parser.add_subparsers(dest="command", required=True)
    setup_cmd = commands.add_parser("setup", help="import requirements, upload the manuals")
    setup_cmd.add_argument("--manuals", required=True, help="folder written by evals/m4_manuals.py")
    run_cmd = commands.add_parser("run", help="assess the cases with one configuration")
    run_cmd.add_argument("--config", required=True, choices=CONFIGS)
    run_cmd.add_argument("--cases", nargs="*", help="case ids (default: all)")
    run_cmd.add_argument("--timeout", type=int, default=1800, help="seconds to wait for findings")
    run_cmd.add_argument("--trace-timeout", type=int, default=300, help="seconds per trace")
    commands.add_parser("report", help="write evals/results/m6_results.md")
    args = parser.parse_args()
    return {"setup": setup, "run": run, "report": report}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
