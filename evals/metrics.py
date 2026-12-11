"""M6 metrics: one row per eval case, then a summary per configuration. Pure functions, no I/O.

Definitions (approved by the owner, 2026-12-11; docs/implementation-plan.md, M6):
- status accuracy: the status compliance-api derived equals the case's expected status;
  also per case type, and as a confusion matrix (expected → derived).
- evidence completeness: the share of the case's expected evidence sections that are cited by a
  verified quote. A section is cited when it is one of the `paths` of a chunk a kept quote comes
  from (same manual). Cross-reference cases count only the last expected section of each
  obligation, the evidence itself (M4 carry note). Cases without expected sections (the
  no-evidence cases) have no value and are left out of the mean.
- quote-verification rate: quotes kept by compliance-api / quotes the model proposed (kept +
  dropped), pooled over all cases.
- latency: the assessment's own trace duration (no SQS queue time); cost: Langfuse's estimate.

The two errors with different product consequences, counted apart (owner, 2026-12-11):
- false claim of full compliance: the derived status is covered but the expected one is not. The
  reviewer is told a requirement is met when it is not: the costly error.
- missed evidence: the case expects evidence and not all of it is cited (evidence completeness
  below 1). The reviewer has to find it: more work, but no false assurance.
"""

from statistics import mean

STATUSES = ["covered", "partial", "possibly_non_compliant", "no_evidence_found"]
CASE_TYPES = [
    "single_section",
    "spread_across_manuals",
    "cross_reference",
    "condition_or_exception",
]


def expected_evidence(case: dict) -> set[str]:
    """The sections a complete answer cites, e.g. {"OM-A 2.1.a"}."""
    sections = set()
    for obligation in case["obligations"]:
        expected = obligation["expected_sections"]
        if not expected:
            continue
        if case["type"] == "cross_reference":
            sections.add(expected[-1])  # the evidence; the earlier ones refer to it
        else:
            sections.update(expected)
    return sections


def evidence_completeness(case: dict, cited: set[str]) -> float | None:
    expected = expected_evidence(case)
    if not expected:
        return None
    return len(expected & cited) / len(expected)


def quote_counts(obligations: list[dict]) -> tuple[int, int]:
    """(kept, dropped) over a stored finding's obligations (compliance-api's JSONB form)."""
    kept = sum(len(o.get("quotes", [])) for o in obligations)
    dropped = sum(len(o.get("dropped_quotes", [])) for o in obligations)
    return kept, dropped


def case_row(case: dict, finding: dict, trace: dict) -> dict:
    """One case's result. finding: ai_status, obligations, cited (sections of kept quotes),
    trace_id. trace: latency_s, cost_usd, model_calls, tool_calls, input/output_tokens."""
    kept, dropped = quote_counts(finding["obligations"])
    cited = set(finding["cited"])
    return {
        "case": case["id"],
        "requirement_ref": case["requirement_ref"],
        "type": case["type"],
        "expected_status": case["expected_status"],
        "status": finding["ai_status"],
        "correct": finding["ai_status"] == case["expected_status"],
        "expected_evidence": sorted(expected_evidence(case)),
        "cited_expected": sorted(expected_evidence(case) & cited),
        "evidence_completeness": evidence_completeness(case, cited),
        "quotes_kept": kept,
        "quotes_dropped": dropped,
        "trace_id": finding["trace_id"],
        **trace,
    }


def summarize(rows: list[dict]) -> dict:
    completeness = [
        r["evidence_completeness"] for r in rows if r["evidence_completeness"] is not None
    ]
    kept = sum(r["quotes_kept"] for r in rows)
    proposed = kept + sum(r["quotes_dropped"] for r in rows)
    by_type = {}
    for case_type in CASE_TYPES:
        typed = [r for r in rows if r["type"] == case_type]
        by_type[case_type] = {"correct": sum(r["correct"] for r in typed), "total": len(typed)}
    false_full = [
        r["case"] for r in rows if r["status"] == "covered" and r["expected_status"] != "covered"
    ]
    missed = [
        r["case"]
        for r in rows
        if r["evidence_completeness"] is not None and r["evidence_completeness"] < 1.0
    ]
    confusion = {e: {d: 0 for d in STATUSES} for e in STATUSES}
    for r in rows:
        confusion[r["expected_status"]][r["status"]] += 1
    return {
        "cases": len(rows),
        "correct": sum(r["correct"] for r in rows),
        "accuracy": sum(r["correct"] for r in rows) / len(rows),
        "by_type": by_type,
        "confusion": confusion,
        "false_full_compliance": false_full,
        "missed_evidence": missed,
        "evidence_completeness": mean(completeness) if completeness else None,
        "quote_verification_rate": kept / proposed if proposed else None,
        "quotes_kept": kept,
        "quotes_proposed": proposed,
        "mean_latency_s": mean(r["latency_s"] for r in rows),
        "max_latency_s": max(r["latency_s"] for r in rows),
        "mean_cost_usd": mean(r["cost_usd"] for r in rows),
        "total_cost_usd": sum(r["cost_usd"] for r in rows),
        "mean_model_calls": mean(r["model_calls"] for r in rows),
        "mean_tool_calls": mean(r["tool_calls"] for r in rows),
    }
