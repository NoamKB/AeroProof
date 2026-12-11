"""Finding detail and review (FR-7, FR-8; docs/api.md #21-#23; M7).

Review rules (owner, 2026-12-11, M7 D6):
- accept: the reviewer agrees; final_status = ai_status.
- change: a different status, with a note; final_status = that status.
- reject: the finding is not a usable conclusion, with a note; final_status stays null. The AI
  status remains visible for transparency, never as an approved conclusion.
- A finding can be reviewed again; every action is one review event (who, before, after, when).
- The AI's finding is never modified by a review: ai_status, obligations and quotes stay as saved.

Locks: a review locks only the finding row. Saving a finding locks run, item, then finding
(runs.py), so the two never wait on each other in opposite order; once a finding is reviewed, a
late delivery of its job keeps it (findings.py).
"""

import logging
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require_reviewer
from app.db import get_session
from app.errors import ApiError
from app.models import Chunk, Document, Finding, Requirement, ReviewEvent, RunItem
from app.requirements import RequirementOut

logger = logging.getLogger(__name__)
router = APIRouter()
SessionDep = Annotated[Session, Depends(get_session)]
ReviewerDep = Annotated[str, Depends(require_reviewer)]

Status = Literal["covered", "partial", "possibly_non_compliant", "no_evidence_found"]


class QuoteOut(BaseModel):
    chunk_id: int
    quote: str
    citation: str | None  # e.g. OM-A 8.3.b; null if the chunk is gone (manual re-ingested)
    document_title: str | None
    page: int | None


class ObligationOut(BaseModel):
    text: str
    label: str  # after quote verification
    proposed_label: str  # the agent's
    queries: list[str]
    quotes: list[QuoteOut]  # verified only
    dropped_quotes: list[dict]


class ReviewEventOut(BaseModel):
    actor: str
    before: dict
    after: dict
    at: datetime


class FindingDetail(BaseModel):
    id: int
    run_id: int
    run_item_id: int
    requirement: RequirementOut
    ai_status: str
    review_status: str
    final_status: str | None
    note: str | None
    obligations: list[ObligationOut]
    rationale: str
    suggested_fix: str | None
    model: str
    prompt_version: str
    trace_id: str | None
    created_at: datetime
    review_events: list[ReviewEventOut]  # oldest first


def get_finding_or_404(session: Session, finding_id: int, lock: bool = False) -> Finding:
    finding = session.get(Finding, finding_id, with_for_update=lock, populate_existing=lock)
    if finding is None:
        raise ApiError(404, "finding_not_found", f"No finding {finding_id}")
    return finding


def finding_detail(session: Session, finding: Finding) -> FindingDetail:
    item = session.get(RunItem, finding.run_item_id)
    requirement = session.get(Requirement, item.requirement_id)
    chunk_ids = {q["chunk_id"] for o in finding.obligations for q in o.get("quotes", [])}
    chunks = {
        chunk.id: (chunk, document)
        for chunk, document in session.execute(
            select(Chunk, Document)
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.id.in_(chunk_ids))
        )
    }

    def quote_out(q: dict) -> QuoteOut:
        chunk, document = chunks.get(q["chunk_id"], (None, None))
        return QuoteOut(
            chunk_id=q["chunk_id"],
            quote=q["quote"],
            citation=f"{document.doc_type or document.title} {chunk.section_path}"
            if chunk
            else None,
            document_title=document.title if document else None,
            page=chunk.page if chunk else None,
        )

    events = session.scalars(
        select(ReviewEvent).where(ReviewEvent.finding_id == finding.id).order_by(ReviewEvent.id)
    )
    return FindingDetail(
        id=finding.id,
        run_id=item.run_id,
        run_item_id=item.id,
        requirement=RequirementOut.model_validate(requirement),
        ai_status=finding.ai_status,
        review_status=finding.review_status,
        final_status=finding.final_status,
        note=finding.note,
        obligations=[
            ObligationOut(
                text=o["text"],
                label=o["label"],
                proposed_label=o.get("proposed_label", o["label"]),
                queries=o.get("queries", []),
                quotes=[quote_out(q) for q in o.get("quotes", [])],
                dropped_quotes=o.get("dropped_quotes", []),
            )
            for o in finding.obligations
        ],
        rationale=finding.rationale,
        suggested_fix=finding.suggested_fix,
        model=finding.model,
        prompt_version=finding.prompt_version,
        trace_id=finding.trace_id,
        created_at=finding.created_at,
        review_events=[
            ReviewEventOut(actor=e.actor, before=e.before, after=e.after, at=e.at) for e in events
        ],
    )


@router.get("/findings/{finding_id}", response_model=FindingDetail)
def get_finding(finding_id: int, session: SessionDep, _: ReviewerDep) -> FindingDetail:
    return finding_detail(session, get_finding_or_404(session, finding_id))


class ReviewIn(BaseModel):
    action: Literal["accept", "change", "reject"]
    final_status: Status | None = None  # change only
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def follows_the_rules(self):
        self.note = (self.note or "").strip() or None
        if self.action == "change" and self.final_status is None:
            raise ValueError("change needs final_status")
        if self.action != "change" and self.final_status is not None:
            raise ValueError("only change sets final_status")
        if self.action in ("change", "reject") and self.note is None:
            raise ValueError(f"{self.action} needs a note")
        return self


def review_state(finding: Finding) -> dict:
    return {
        "review_status": finding.review_status,
        "final_status": finding.final_status,
        "note": finding.note,
    }


@router.post("/findings/{finding_id}/review", response_model=FindingDetail)
def review_finding(
    finding_id: int, body: ReviewIn, session: SessionDep, reviewer: ReviewerDep
) -> FindingDetail:
    finding = get_finding_or_404(session, finding_id, lock=True)
    if body.action == "change" and body.final_status == finding.ai_status:
        raise ApiError(
            422, "status_unchanged", "The new status equals the AI status; accept it instead"
        )
    before = review_state(finding)
    if body.action == "accept":
        finding.review_status, finding.final_status = "accepted", finding.ai_status
    elif body.action == "change":
        finding.review_status, finding.final_status = "changed", body.final_status
    else:
        finding.review_status, finding.final_status = "rejected", None
    finding.note = body.note
    session.add(
        ReviewEvent(
            finding_id=finding.id, actor=reviewer, before=before, after=review_state(finding)
        )
    )
    session.commit()
    logger.info(
        "finding reviewed finding_id=%s action=%s final_status=%s",
        finding_id,
        body.action,
        finding.final_status,
    )
    return finding_detail(session, finding)
