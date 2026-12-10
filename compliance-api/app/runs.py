"""Runs: assess a set of requirements against the loaded manuals (FR-4/FR-5, docs/api.md #14).

M5 has only the minimal path: the reviewer names the requirements; the run starts at once with one
assess_requirement job per item. Planning (a request → proposed checklist → approval), progress,
item failure and run completion come in M7 (owner decision 2026-12-10, D3).
"""

import logging
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.auth import require_reviewer
from app.aws import send_job
from app.db import get_session
from app.errors import ApiError
from app.models import Document, Requirement, Run, RunItem

logger = logging.getLogger(__name__)
router = APIRouter()
SessionDep = Annotated[Session, Depends(get_session)]
ReviewerDep = Annotated[str, Depends(require_reviewer)]


class RunIn(BaseModel):
    request_text: str = Field(min_length=1, max_length=2000)
    requirement_ids: list[int] = Field(min_length=1, max_length=100)


class RunItemOut(BaseModel):
    id: int
    requirement_id: int
    job_status: str  # pending → queued once its job is on the queue (more states in M7)


class RunOut(BaseModel):
    id: int
    request_text: str
    status: str
    items: list[RunItemOut]


def assess_job(item: RunItem, requirement: Requirement) -> dict:
    """The job carries the requirement itself (M5 D1): requirements never change once imported
    (A11), so the worker needs no extra call to read it."""
    return {
        "run_id": item.run_id,
        "run_item_id": item.id,
        "requirement": {
            "id": requirement.id,
            "ref": requirement.ref,
            "topic": requirement.topic,
            "text": requirement.text,
            "language": requirement.language,
        },
    }


@router.post("/runs", status_code=202, response_model=RunOut)
def create_run(body: RunIn, session: SessionDep, reviewer: ReviewerDep) -> RunOut:
    ids = list(dict.fromkeys(body.requirement_ids))  # drop repeats, keep the order
    requirements = {
        r.id: r for r in session.scalars(select(Requirement).where(Requirement.id.in_(ids)))
    }
    unknown = [i for i in ids if i not in requirements]
    if unknown:
        raise ApiError(
            422,
            "unknown_requirements",
            f"No requirement with id {', '.join(map(str, unknown))}",
            details={"requirement_ids": unknown},
        )

    # Nothing searchable: every item would end no_evidence_found after spending LLM and
    # embedding calls. Any one ready manual is enough (no manual types required)
    if not session.scalar(select(exists().where(Document.status == "ready"))):
        raise ApiError(409, "no_ready_documents", "No manual is ready; upload one and wait for it")

    run = Run(request_text=body.request_text.strip(), status="running", created_by=reviewer)
    session.add(run)
    session.flush()
    items = [RunItem(run_id=run.id, requirement_id=i) for i in ids]
    session.add_all(items)
    # Commit before sending the jobs: the worker must find the run item when a message arrives
    session.commit()

    not_queued = []
    for item in items:
        try:
            send_job("assess_requirement", assess_job(item, requirements[item.requirement_id]))
            item.job_status = "queued"
        except (BotoCoreError, ClientError):
            logger.exception("could not send assess job run_item_id=%s", item.id)
            not_queued.append(item.id)
    session.commit()
    logger.info("run created run_id=%s items=%s not_queued=%s", run.id, len(items), not_queued)

    if not_queued:
        # Items stay pending; retrying an item is M7 (item retry)
        raise ApiError(
            503,
            "service_unavailable",
            f"{len(not_queued)} of {len(items)} items could not be queued",
            details={"run_id": run.id, "run_item_ids": not_queued},
        )
    return RunOut(
        id=run.id,
        request_text=run.request_text,
        status=run.status,
        items=[
            RunItemOut(id=i.id, requirement_id=i.requirement_id, job_status=i.job_status)
            for i in items
        ],
    )
