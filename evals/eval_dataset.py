"""M4: validate the controlled evaluation dataset (decisions D2, D3; spec §9).

Three files:
- Requirement library (CSV/XLSX, headers ref, topic, text: D6). Checked with compliance-api's own
  import parser, so a library that validates here also imports.
- Assessment cases (JSON list), one per requirement assessed:
    {"id": "C01", "requirement_ref": "EVAL-FUEL-01", "type": "single_section",
     "expected_status": "covered",
     "obligations": [{"text": "...", "expected_label": "covered",
                      "expected_sections": ["OM-A 2.1.a"]}]}
  type: single_section | spread_across_manuals | cross_reference | condition_or_exception.
  expected_label: covered | contradicted | not_found (A2). In a cross_reference case the last
  expected section is the evidence and the earlier ones refer to it (not required in M6).
  expected_status must follow from the labels by the status rule (A9, spec §5), so a case can
  never contradict itself.
- Planning requests (JSON list), over a separate requirement library (D3):
    {"id": "P01", "request": "...", "expected_refs": ["IFR-12", "IFR-30"]}

Expected outcomes are written or approved by the owner, never taken from system output.

Usage (from the repo root; compliance-api's environment has the import parser):
  uv run --project compliance-api python evals/eval_dataset.py \\
    --requirements evals/datasets/requirements_m4.csv \\
    --cases evals/datasets/assessment_cases.json \\
    [--manual-paths PATHS.json] [--planning PLANNING.json --planning-library LIBRARY.xlsx]
Exit code 1 and every problem listed when anything is invalid.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compliance-api"))

from app.errors import ApiError  # noqa: E402
from app.models import FINDING_STATUSES  # noqa: E402
from app.requirements import parse_requirements, read_rows  # noqa: E402

CASE_TYPES = (
    "single_section",
    "spread_across_manuals",
    "cross_reference",
    "condition_or_exception",
)
LABELS = ("covered", "contradicted", "not_found")
DOC_TYPES = ("OM-A", "OM-B", "OM-C", "OM-D", "MCM", "SMS", "ERP", "MEL")


def expected_status(labels: list[str]) -> str:
    """The status rule of spec §5 / A9. compliance-api will own it (M5); kept equal to it here."""
    if "contradicted" in labels:
        return "possibly_non_compliant"
    if all(label == "covered" for label in labels):
        return "covered"
    if "covered" not in labels:
        return "no_evidence_found"
    return "partial"


def load_library(path: str) -> list[dict]:
    try:
        return parse_requirements(read_rows(path, Path(path).read_bytes()))
    except ApiError as exc:
        raise SystemExit(f"{path}: {exc.message}") from None


def load_json_list(path: str) -> list:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SystemExit(f"{path}: must be a JSON list")
    return data


def check_ids(items: list, name: str, errors: list[str]) -> None:
    counts = Counter(item.get("id") for item in items if isinstance(item, dict))
    for item_id, count in counts.items():
        if not item_id:
            errors.append(f"{name}: an entry has no id")
        elif count > 1:
            errors.append(f"{name}: id {item_id} appears {count} times")


def check_section(section, where: str, errors: list[str], manual_paths: dict | None) -> None:
    """A section reference: the manual's doc_type, one space, a section path ("OM-A 2.1.a").
    With manual_paths (from evals/m4_manuals.py --paths), the path must exist in that manual."""
    parts = section.split(" ", 1) if isinstance(section, str) else []
    if len(parts) != 2 or parts[0] not in DOC_TYPES or not parts[1].strip():
        errors.append(f"{where}: section {section!r} is not '<{'|'.join(DOC_TYPES)}> <path>'")
    elif manual_paths is not None and parts[1] not in manual_paths.get(parts[0], []):
        errors.append(f"{where}: section {section!r} does not exist in the manuals")


def check_cases(cases: list, refs: set[str], errors: list[str], manual_paths=None) -> None:
    check_ids(cases, "cases", errors)
    for n, case in enumerate(cases, start=1):
        if not isinstance(case, dict):
            errors.append(f"case #{n}: not an object")
            continue
        where = f"case {case.get('id') or f'#{n}'}"
        if case.get("requirement_ref") not in refs:
            ref = case.get("requirement_ref")
            errors.append(f"{where}: requirement_ref {ref!r} not in library")
        if case.get("type") not in CASE_TYPES:
            errors.append(f"{where}: type {case.get('type')!r} not one of {', '.join(CASE_TYPES)}")
        obligations = case.get("obligations")
        if not isinstance(obligations, list) or not obligations:
            errors.append(f"{where}: needs at least one obligation")
            continue
        labels = []
        for i, obligation in enumerate(obligations, start=1):
            at = f"{where} obligation {i}"
            if not isinstance(obligation, dict) or not str(obligation.get("text", "")).strip():
                errors.append(f"{at}: needs a text")
                continue
            label, sections = obligation.get("expected_label"), obligation.get("expected_sections")
            labels.append(label)
            if label not in LABELS:
                errors.append(f"{at}: expected_label {label!r} not one of {', '.join(LABELS)}")
            if not isinstance(sections, list):
                errors.append(f"{at}: expected_sections must be a list")
                continue
            if label in ("covered", "contradicted") and not sections:
                errors.append(f"{at}: a {label} obligation needs its expected sections")
            if label == "not_found" and sections:
                errors.append(f"{at}: a not_found obligation has no expected sections")
            for section in sections:
                check_section(section, at, errors, manual_paths)
        status = case.get("expected_status")
        if status not in FINDING_STATUSES:
            errors.append(f"{where}: expected_status {status!r} not one of {FINDING_STATUSES}")
        elif len(labels) == len(obligations) and all(label in LABELS for label in labels):
            derived = expected_status(labels)
            if status != derived:
                errors.append(f"{where}: expected_status {status} but its labels give {derived}")


def check_planning(requests: list, refs: set[str], errors: list[str]) -> None:
    check_ids(requests, "planning", errors)
    for n, request in enumerate(requests, start=1):
        if not isinstance(request, dict):
            errors.append(f"planning #{n}: not an object")
            continue
        where = f"planning {request.get('id') or f'#{n}'}"
        if not str(request.get("request", "")).strip():
            errors.append(f"{where}: needs a request text")
        expected = request.get("expected_refs")
        if not isinstance(expected, list) or not expected:
            errors.append(f"{where}: needs at least one expected ref")
            continue
        for ref in expected:
            if ref not in refs:
                errors.append(f"{where}: expected ref {ref!r} not in the planning library")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--requirements", required=True)
    parser.add_argument("--cases", required=True)
    parser.add_argument("--manual-paths", help="section paths per manual (m4_manuals.py --paths)")
    parser.add_argument("--planning")
    parser.add_argument("--planning-library")
    args = parser.parse_args()
    if bool(args.planning) != bool(args.planning_library):
        parser.error("--planning and --planning-library go together")

    errors: list[str] = []
    library = load_library(args.requirements)
    cases = load_json_list(args.cases)
    manual_paths = json.loads(Path(args.manual_paths).read_text()) if args.manual_paths else None
    check_cases(cases, {r["ref"] for r in library}, errors, manual_paths)
    topics = Counter(r["topic"] for r in library)
    print(f"requirements: {len(library)} in {len(topics)} topics {dict(topics)}")
    print(f"cases: {len(cases)}  types {dict(Counter(c.get('type') for c in cases))}")
    print(f"       statuses {dict(Counter(c.get('expected_status') for c in cases))}")
    if args.planning:
        planning = load_json_list(args.planning)
        check_planning(planning, {r["ref"] for r in load_library(args.planning_library)}, errors)
        print(f"planning requests: {len(planning)}")

    for error in errors:
        print("ERROR", error)
    print("valid" if not errors else f"{len(errors)} problem(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
