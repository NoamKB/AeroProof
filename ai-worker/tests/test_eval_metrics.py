"""M6 metric definitions (evals/metrics.py): the numbers the configurations are compared on.

evals/ is a folder of scripts, not a package; its metrics module has no dependencies, so it is
imported from its path. Runs with the worker tests (CI).
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evals"))
import metrics  # noqa: E402

SINGLE = {
    "id": "C01", "requirement_ref": "EVAL-1", "type": "single_section",
    "expected_status": "covered",
    "obligations": [{"expected_sections": ["OM-A 2.1.a"]}],
}  # fmt: skip
SPREAD_PARTIAL = {
    "id": "C07", "requirement_ref": "EVAL-7", "type": "spread_across_manuals",
    "expected_status": "partial",
    "obligations": [{"expected_sections": ["OM-A 4.2.a.ii"]},
                    {"expected_sections": ["OM-C 2.2.a"]}, {"expected_sections": []}],
}  # fmt: skip
CROSS_REF = {
    "id": "C04", "requirement_ref": "EVAL-4", "type": "cross_reference",
    "expected_status": "covered",
    "obligations": [{"expected_sections": ["OM-A 2.1.f", "OM-A 4.1.c"]}],
}  # fmt: skip
NO_EVIDENCE = {
    "id": "C13", "requirement_ref": "EVAL-13", "type": "single_section",
    "expected_status": "no_evidence_found", "obligations": [{"expected_sections": []}],
}  # fmt: skip


@pytest.mark.parametrize(
    ("case", "cited", "expected"),
    [
        (SINGLE, {"OM-A 2.1.a"}, 1.0),
        (SINGLE, {"OM-A 2.1.b"}, 0.0),  # a neighbouring section is not the evidence
        (SINGLE, {"OM-C 2.1.a"}, 0.0),  # same path, other manual
        (SPREAD_PARTIAL, {"OM-A 4.2.a.ii"}, 0.5),  # one of two manuals
        (SPREAD_PARTIAL, {"OM-A 4.2.a.ii", "OM-C 2.2.a", "OM-D 1.1.a"}, 1.0),  # extra is fine
        (CROSS_REF, {"OM-A 4.1.c"}, 1.0),  # the evidence alone is complete (M4 carry note)
        (CROSS_REF, {"OM-A 2.1.f"}, 0.0),  # the referring section alone is not
        (NO_EVIDENCE, set(), None),  # nothing to find: left out of the mean
    ],
)
def test_evidence_completeness(case, cited, expected):
    assert metrics.evidence_completeness(case, cited) == expected


def trace(latency=10.0, cost=0.1) -> dict:
    return {"latency_s": latency, "cost_usd": cost, "model_calls": 5, "tool_calls": 4}


def finding(status, cited=(), kept=1, dropped=0) -> dict:
    quotes = [{"chunk_id": 1, "quote": "q"}] * kept
    drops = [{"chunk_id": 1, "quote": "x"}] * dropped
    obligations = [{"quotes": quotes, "dropped_quotes": drops}]
    return {"ai_status": status, "obligations": obligations, "cited": list(cited), "trace_id": "t"}


def test_case_row_and_summary():
    rows = [
        metrics.case_row(SINGLE, finding("covered", {"OM-A 2.1.a"}, kept=2), trace(10, 0.1)),
        metrics.case_row(
            CROSS_REF, finding("partial", {"OM-A 2.1.f"}, kept=1, dropped=1), trace(20, 0.3)
        ),  # fmt: skip
        metrics.case_row(NO_EVIDENCE, finding("no_evidence_found", kept=0), trace(30, 0.2)),
    ]

    assert [r["correct"] for r in rows] == [True, False, True]
    assert rows[1]["cited_expected"] == [] and rows[1]["expected_evidence"] == ["OM-A 4.1.c"]

    summary = metrics.summarize(rows)
    assert summary["correct"] == 2 and summary["accuracy"] == pytest.approx(2 / 3)
    assert summary["by_type"]["single_section"] == {"correct": 2, "total": 2}
    assert summary["by_type"]["cross_reference"] == {"correct": 0, "total": 1}
    assert summary["confusion"]["covered"]["partial"] == 1
    assert summary["confusion"]["no_evidence_found"]["no_evidence_found"] == 1
    assert summary["evidence_completeness"] == 0.5  # (1.0 + 0.0) / 2: C13 left out
    assert summary["quote_verification_rate"] == 0.75  # 3 kept of 4 proposed, pooled
    assert summary["mean_latency_s"] == 20 and summary["max_latency_s"] == 30
    assert summary["mean_cost_usd"] == pytest.approx(0.2)
    assert summary["total_cost_usd"] == pytest.approx(0.6)


def test_no_quotes_at_all_has_no_verification_rate():
    rows = [metrics.case_row(NO_EVIDENCE, finding("no_evidence_found", kept=0), trace())]

    assert metrics.summarize(rows)["quote_verification_rate"] is None


def test_false_compliance_and_missed_evidence_are_counted_apart():
    rows = [
        # partial expected, covered derived, all evidence cited: a false claim, nothing missed
        metrics.case_row(
            SPREAD_PARTIAL, finding("covered", {"OM-A 4.2.a.ii", "OM-C 2.2.a"}), trace()
        ),  # fmt: skip
        # covered expected, nothing found: no false claim, all evidence missed (completeness 0.0)
        metrics.case_row(SINGLE, finding("no_evidence_found", kept=0), trace()),
        # no evidence expected and none claimed: neither
        metrics.case_row(NO_EVIDENCE, finding("no_evidence_found", kept=0), trace()),
        # covered and correct, complete: neither
        metrics.case_row(CROSS_REF, finding("covered", {"OM-A 4.1.c"}), trace()),
    ]

    summary = metrics.summarize(rows)

    assert summary["false_full_compliance"] == ["C07"]
    assert summary["missed_evidence"] == ["C01"]
