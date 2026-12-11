"""XLSX export of a run's matrix, with the review state (FR-9; docs/api.md #24; M7).

One row per included requirement. "Final status" holds only a reviewer's decision (accept or
change); a rejected finding has none, and its AI status is shown only as the AI's proposal
(owner, 2026-12-11). The "Conclusion" column says in words which of these a row is, so the sheet
is never read as approving what nobody reviewed.
"""

import io
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require_reviewer
from app.db import get_session
from app.errors import ApiError
from app.models import Finding, ReviewEvent, Run
from app.runs import run_out

router = APIRouter()
SessionDep = Annotated[Session, Depends(get_session)]
ReviewerDep = Annotated[str, Depends(require_reviewer)]

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STATUS_LABELS = {
    "covered": "Covered",
    "partial": "Partial",
    "possibly_non_compliant": "Possibly non-compliant",
    "no_evidence_found": "No evidence found",
}
LABELS = {"covered": "Covered", "contradicted": "Contradicted", "not_found": "Not found"}
COLUMNS = [
    ("Ref", 14),
    ("Topic", 16),
    ("Requirement", 60),
    ("Conclusion", 34),
    ("Final status (reviewer)", 22),
    ("AI status (proposal)", 22),
    ("Review", 12),
    ("Reviewer note", 40),
    ("Manual references", 28),
    ("Obligations", 60),
    ("Rationale", 60),
    ("Suggested fix", 50),
    ("Reviewed by", 14),
    ("Reviewed at (UTC)", 18),
    ("Model", 18),
    ("Prompt version", 14),
]


def conclusion(job_status: str, finding: Finding | None) -> str:
    if finding is None:
        return "Assessment failed" if job_status == "failed" else "Not assessed yet"
    if finding.review_status == "rejected":
        return "Rejected by reviewer: no conclusion"
    if finding.review_status == "pending":
        return f"Not reviewed (AI proposal: {STATUS_LABELS[finding.ai_status]})"
    return STATUS_LABELS[finding.final_status]


def obligations_text(finding: Finding) -> str:
    return "\n".join(
        f"{LABELS.get(o['label'], o['label'])}: {o['text']}" for o in finding.obligations
    )


def utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


def put(sheet, row: int, column: int, value) -> None:
    cell = sheet.cell(row=row, column=column, value=value)
    if isinstance(value, str) and value.startswith("="):
        cell.data_type = "s"  # text from a manual or the LLM is never run as a formula
    cell.alignment = Alignment(wrap_text=True, vertical="top")


def workbook(session: Session, run_id: int) -> bytes:
    run = run_out(session, run_id)
    items = [i for i in run.items if i.included]
    finding_ids = [i.finding.id for i in items if i.finding]
    findings = {
        f.id: f for f in session.scalars(select(Finding).where(Finding.id.in_(finding_ids)))
    }
    last_review: dict[int, ReviewEvent] = {}
    for event in session.scalars(
        select(ReviewEvent).where(ReviewEvent.finding_id.in_(finding_ids)).order_by(ReviewEvent.id)
    ):
        last_review[event.finding_id] = event

    book = Workbook()
    matrix = book.active
    matrix.title = "Matrix"
    for column, (title, width) in enumerate(COLUMNS, start=1):
        put(matrix, 1, column, title)
        matrix.cell(row=1, column=column).font = Font(bold=True)
        matrix.column_dimensions[matrix.cell(row=1, column=column).column_letter].width = width
    matrix.freeze_panes = "A2"

    for row, item in enumerate(items, start=2):
        finding = findings.get(item.finding.id) if item.finding else None
        event = last_review.get(finding.id) if finding else None
        reviewed = finding is not None and finding.review_status != "pending"
        values = [
            item.requirement.ref,
            item.requirement.topic,
            item.requirement.text,
            conclusion(item.job_status, finding),
            STATUS_LABELS[finding.final_status] if finding and finding.final_status else None,
            STATUS_LABELS[finding.ai_status] if finding else None,
            finding.review_status if finding else None,
            finding.note if finding else None,
            "\n".join(item.finding.references) if item.finding else None,
            obligations_text(finding) if finding else None,
            finding.rationale if finding else None,
            finding.suggested_fix if finding else None,
            event.actor if reviewed and event else None,
            utc(event.at) if reviewed and event else None,
            finding.model if finding else None,
            finding.prompt_version if finding else None,
        ]
        for column, value in enumerate(values, start=1):
            put(matrix, row, column, value)

    about = book.create_sheet("Run")
    rows = [
        ("Run", run.id),
        ("Request", run.request_text),
        ("Status", run.status),
        ("Created by", run.created_by),
        ("Created at (UTC)", utc(run.created_at)),
        ("Exported at (UTC)", utc(datetime.now(UTC))),
        ("Requirements assessed", f"{run.counts.done} of {run.counts.included}"),
        ("Failed", run.counts.failed),
        (
            "Note",
            "Final status is set only by a reviewer (accept or change). A rejected finding has no "
            "final status; its AI status is shown as the AI's proposal, not as a conclusion. "
            "AeroProof is a decision-support tool, not a compliance authority.",
        ),
    ]
    for row, (label, value) in enumerate(rows, start=1):
        put(about, row, 1, label)
        about.cell(row=row, column=1).font = Font(bold=True)
        put(about, row, 2, value)
    about.column_dimensions["A"].width = 24
    about.column_dimensions["B"].width = 90

    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@router.get("/runs/{run_id}/export")
def export_run(run_id: int, session: SessionDep, _: ReviewerDep) -> Response:
    if session.get(Run, run_id) is None:
        raise ApiError(404, "run_not_found", f"No run {run_id}")
    return Response(
        content=workbook(session, run_id),
        media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="aeroproof-run-{run_id}.xlsx"'},
    )
