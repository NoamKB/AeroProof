"""Runs: plan, approve, assess, follow (FR-4, FR-5, FR-6; docs/api.md #14-#20; M7).

Run lifecycle:

    planning ──► plan_ready ──► running ──► completed ──► running (an item is retried)
       plan job     approve        every included item done or failed

POST /runs with `requirement_ids` skips planning and starts `running` at once (the reviewer's own
choice, and the eval harness). A failed or impossible plan leaves the run `plan_ready` with an empty
checklist and an `error_code`: the reviewer picks the requirements by hand (spec §9).

Run item (its assessment job): pending ──► queued ──► done | failed; failed or pending ──► queued
(retry). `done` is final for job reports: a late failure report or a re-queue never overwrites it.
An item is marked `queued` before its job is sent; if SQS refuses the job it goes back to `pending`
with `error_code: enqueue_failed`, and the reviewer can retry it. Items the reviewer excluded
(`included: false`) are never queued and never count towards completion.

Locking order, everywhere: the run row, then its items, then a finding. Every change to a run's
items locks the run first, so completion is decided exactly once and no two transactions wait on
each other in opposite order.
"""

import logging
from collections import Counter
from datetime import datetime
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.auth import require_reviewer, require_service
from app.aws import JobTooLarge, send_job
from app.db import get_session
from app.errors import ApiError
from app.models import Chunk, Document, Evidence, Finding, Requirement, Run, RunItem
from app.requirements import RequirementOut

logger = logging.getLogger(__name__)
router = APIRouter()
internal_router = APIRouter(prefix="/internal", dependencies=[Depends(require_service)])
SessionDep = Annotated[Session, Depends(get_session)]
ReviewerDep = Annotated[str, Depends(require_reviewer)]

UNFINISHED = ("pending", "queued")
SEND_ERRORS = (BotoCoreError, ClientError, JobTooLarge)


# ---------------------------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------------------------


class RunIn(BaseModel):
    request_text: str = Field(min_length=1, max_length=2000)
    # Absent: the planner proposes the checklist. Given: these requirements, assessed at once
    requirement_ids: list[int] | None = Field(default=None, min_length=1, max_length=100)


class ApproveIn(BaseModel):
    requirement_ids: list[int] = Field(min_length=1, max_length=100)  # the final checklist


class Counts(BaseModel):
    """Over the included items only."""

    included: int = 0
    pending: int = 0
    queued: int = 0
    done: int = 0
    failed: int = 0


class FindingSummary(BaseModel):
    id: int
    ai_status: str
    review_status: str
    final_status: str | None  # null while pending, and for a rejected finding
    references: list[str]  # manual sections cited by verified quotes, e.g. OM-A 8.3.b


class RunItemOut(BaseModel):
    id: int
    requirement_id: int
    requirement: RequirementOut
    included: bool
    planner_reason: str | None
    job_status: str
    error_code: str | None
    attempts: int
    finding: FindingSummary | None


class RunSummary(BaseModel):
    id: int
    request_text: str
    status: str
    error_code: str | None
    created_by: str
    created_at: datetime
    counts: Counts


class RunOut(RunSummary):
    items: list[RunItemOut]


# ---------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------


def lock_run(session: Session, run_id: int) -> Run:
    """The run row, locked (FOR UPDATE) and re-read: the first lock of every change to a run."""
    run = session.get(Run, run_id, with_for_update=True, populate_existing=True)
    if run is None:
        raise ApiError(404, "run_not_found", f"No run {run_id}")
    return run


def refresh_run_status(session: Session, run: Run) -> None:
    """running ⇄ completed from the included items. Call with the run row locked."""
    if run.status not in ("running", "completed"):
        return
    unfinished = session.scalar(
        select(
            exists().where(
                RunItem.run_id == run.id,
                RunItem.included.is_(True),
                RunItem.job_status.in_(UNFINISHED),
            )
        )
    )
    run.status = "running" if unfinished else "completed"


def check_requirements(session: Session, ids: list[int]) -> list[int]:
    """The ids without repeats (order kept); 422 when any is unknown."""
    ids = list(dict.fromkeys(ids))
    known = set(session.scalars(select(Requirement.id).where(Requirement.id.in_(ids))))
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise ApiError(
            422,
            "unknown_requirements",
            f"No requirement with id {', '.join(map(str, unknown))}",
            details={"requirement_ids": unknown},
        )
    return ids


def check_ready_documents(session: Session) -> None:
    # Nothing searchable: every item would end no_evidence_found after spending LLM and
    # embedding calls. Any one ready manual is enough (no manual types required)
    if not session.scalar(select(exists().where(Document.status == "ready"))):
        raise ApiError(409, "no_ready_documents", "No manual is ready; upload one and wait for it")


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


def send_assess_jobs(session: Session, run_id: int, item_ids: list[int]) -> list[int]:
    """Send the jobs of items already committed as `queued`. An item whose job SQS refused goes back
    to `pending` (`enqueue_failed`, retryable). Returns those item ids."""
    rows = session.execute(
        select(RunItem, Requirement)
        .join(Requirement, Requirement.id == RunItem.requirement_id)
        .where(RunItem.id.in_(item_ids))
        .order_by(RunItem.id)
    ).all()
    not_sent = []
    for item, requirement in rows:
        try:
            send_job("assess_requirement", assess_job(item, requirement))
        except SEND_ERRORS:
            logger.exception("could not send assess job run_item_id=%s", item.id)
            not_sent.append(item.id)
    if not_sent:
        run = lock_run(session, run_id)
        items = session.scalars(
            select(RunItem)
            .where(RunItem.id.in_(not_sent))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        for item in items:
            if item.job_status == "queued":  # never undo a result that already came back
                item.job_status, item.error_code = "pending", "enqueue_failed"
        refresh_run_status(session, run)
        session.commit()
    return not_sent


def not_queued_error(run_id: int, not_sent: list[int], total: int) -> ApiError:
    return ApiError(
        503,
        "service_unavailable",
        f"{len(not_sent)} of {total} items could not be queued; retry them",
        details={"run_id": run_id, "run_item_ids": not_sent},
    )


def references(session: Session, finding_ids: list[int]) -> dict[int, list[str]]:
    """The manual sections each finding's verified quotes come from, e.g. ["OM-A 8.3.b"]."""
    rows = session.execute(
        select(Evidence.finding_id, Document.doc_type, Document.title, Chunk.section_path)
        .join(Chunk, Chunk.id == Evidence.chunk_id)
        .join(Document, Document.id == Chunk.document_id)
        .where(Evidence.finding_id.in_(finding_ids))
    ).all()
    found: dict[int, set[str]] = {}
    for finding_id, doc_type, title, section_path in rows:
        found.setdefault(finding_id, set()).add(f"{doc_type or title} {section_path}")
    return {finding_id: sorted(refs) for finding_id, refs in found.items()}


def counts_of(items: list[RunItem]) -> Counts:
    included = [i for i in items if i.included]
    by_status = Counter(i.job_status for i in included)
    return Counts(included=len(included), **by_status)


def summary_of(run: Run, counts: Counts) -> dict:
    return {
        "id": run.id,
        "request_text": run.request_text,
        "status": run.status,
        "error_code": run.error_code,
        "created_by": run.created_by,
        "created_at": run.created_at,
        "counts": counts,
    }


def run_out(session: Session, run_id: int) -> RunOut:
    run = session.get(Run, run_id, populate_existing=True)
    rows = session.execute(
        select(RunItem, Requirement)
        .join(Requirement, Requirement.id == RunItem.requirement_id)
        .where(RunItem.run_id == run_id)
        .order_by(RunItem.id)
    ).all()
    item_ids = [item.id for item, _ in rows]
    findings = {
        f.run_item_id: f
        for f in session.scalars(select(Finding).where(Finding.run_item_id.in_(item_ids)))
    }
    refs = references(session, [f.id for f in findings.values()])
    items = []
    for item, requirement in rows:
        finding = findings.get(item.id)
        items.append(
            RunItemOut(
                id=item.id,
                requirement_id=item.requirement_id,
                requirement=RequirementOut.model_validate(requirement),
                included=item.included,
                planner_reason=item.planner_reason,
                job_status=item.job_status,
                error_code=item.error_code,
                attempts=item.attempts,
                finding=None
                if finding is None
                else FindingSummary(
                    id=finding.id,
                    ai_status=finding.ai_status,
                    review_status=finding.review_status,
                    final_status=finding.final_status,
                    references=refs.get(finding.id, []),
                ),
            )
        )
    return RunOut(**summary_of(run, counts_of([item for item, _ in rows])), items=items)


# ---------------------------------------------------------------------------------------------
# Reviewer endpoints
# ---------------------------------------------------------------------------------------------


def library_payload(run: Run, library: list[Requirement]) -> dict:
    """The plan job carries the whole requirement library (M7 D3): no extra call for the worker."""
    return {
        "run_id": run.id,
        "request_text": run.request_text,
        "library": [
            {"id": r.id, "ref": r.ref, "topic": r.topic, "text": r.text, "language": r.language}
            for r in library
        ],
    }


@router.post("/runs", status_code=202, response_model=RunOut)
def create_run(body: RunIn, session: SessionDep, reviewer: ReviewerDep) -> RunOut:
    if body.requirement_ids is None:
        return start_planning(body.request_text.strip(), session, reviewer)

    ids = check_requirements(session, body.requirement_ids)
    check_ready_documents(session)
    run = Run(request_text=body.request_text.strip(), status="running", created_by=reviewer)
    session.add(run)
    session.flush()
    items = [RunItem(run_id=run.id, requirement_id=i, job_status="queued") for i in ids]
    session.add_all(items)
    # Commit before sending the jobs: the worker must find the run item when a message arrives
    session.commit()
    not_sent = send_assess_jobs(session, run.id, [i.id for i in items])
    logger.info("run created run_id=%s items=%s not_queued=%s", run.id, len(items), not_sent)
    if not_sent:
        raise not_queued_error(run.id, not_sent, len(items))
    return run_out(session, run.id)


def start_planning(request_text: str, session: Session, reviewer: str) -> RunOut:
    library = list(session.scalars(select(Requirement).order_by(Requirement.id)))
    check_ready_documents(session)
    if not library:
        raise ApiError(
            409, "no_requirements", "No requirement is imported; import the library first"
        )
    run = Run(request_text=request_text, status="planning", created_by=reviewer)
    session.add(run)
    session.commit()
    try:
        send_job("plan_run", library_payload(run, library))
    except JobTooLarge:
        # Too big for one message: the reviewer picks the checklist by hand, as after a failed plan
        logger.warning("plan job too large run_id=%s requirements=%s", run.id, len(library))
        fail_planning(session, run.id, "library_too_large")
    except (BotoCoreError, ClientError):
        logger.exception("could not send plan job run_id=%s", run.id)
        fail_planning(session, run.id, "enqueue_failed")
        raise ApiError(
            503,
            "service_unavailable",
            "Planning could not be started; choose the requirements by hand",
            details={"run_id": run.id},
        ) from None
    logger.info("run created run_id=%s planning library=%s", run.id, len(library))
    return run_out(session, run.id)


def fail_planning(session: Session, run_id: int, error_code: str) -> None:
    run = lock_run(session, run_id)
    if run.status == "planning":
        run.status, run.error_code = "plan_ready", error_code
    session.commit()


@router.post("/runs/{run_id}/approve", response_model=RunOut)
def approve_run(run_id: int, body: ApproveIn, session: SessionDep, _: ReviewerDep) -> RunOut:
    """The reviewer's final checklist, sent once: proposals left out are kept, `included: false`;
    requirements added by hand get new items. Only a run whose plan is ready."""
    run = lock_run(session, run_id)
    if run.status != "plan_ready":
        raise ApiError(
            409, "invalid_run_state", f"Run {run_id} is {run.status}; only a ready plan is approved"
        )
    ids = check_requirements(session, body.requirement_ids)
    check_ready_documents(session)

    existing = {
        item.requirement_id: item
        for item in session.scalars(
            select(RunItem).where(RunItem.run_id == run_id).with_for_update()
        )
    }
    for requirement_id, item in existing.items():
        item.included = requirement_id in ids
    session.add_all(
        RunItem(run_id=run_id, requirement_id=i, included=True) for i in ids if i not in existing
    )
    session.flush()
    included = list(
        session.scalars(select(RunItem).where(RunItem.run_id == run_id, RunItem.included.is_(True)))
    )
    for item in included:
        item.job_status, item.error_code = "queued", None
    run.status = "running"
    session.commit()

    not_sent = send_assess_jobs(session, run_id, [i.id for i in included])
    logger.info("run approved run_id=%s items=%s not_queued=%s", run_id, len(included), not_sent)
    if not_sent:
        raise not_queued_error(run_id, not_sent, len(included))
    return run_out(session, run_id)


@router.post("/runs/{run_id}/items/{item_id}/retry", response_model=RunOut)
def retry_item(run_id: int, item_id: int, session: SessionDep, _: ReviewerDep) -> RunOut:
    """Queue a failed item again, or one whose job never reached the queue."""
    run = lock_run(session, run_id)
    item = session.get(RunItem, item_id, with_for_update=True, populate_existing=True)
    if item is None or item.run_id != run_id:
        raise ApiError(404, "run_item_not_found", f"No item {item_id} in run {run_id}")
    if run.status not in ("running", "completed"):
        raise ApiError(409, "invalid_run_state", f"Run {run_id} is {run.status}; nothing to retry")
    if not item.included or item.job_status not in ("failed", "pending"):
        raise ApiError(
            409,
            "invalid_item_state",
            f"Item {item_id} is {item.job_status}; only a failed one is retried",
        )
    item.job_status, item.error_code = "queued", None
    item.attempts += 1
    run.status = "running"
    session.commit()

    not_sent = send_assess_jobs(session, run_id, [item_id])
    logger.info("item retried run_id=%s run_item_id=%s queued=%s", run_id, item_id, not not_sent)
    if not_sent:
        raise not_queued_error(run_id, not_sent, 1)
    return run_out(session, run_id)


@router.get("/runs", response_model=list[RunSummary])
def list_runs(session: SessionDep, _: ReviewerDep) -> list[RunSummary]:
    runs = list(session.scalars(select(Run).order_by(Run.id.desc())))
    items = session.scalars(select(RunItem).where(RunItem.run_id.in_([r.id for r in runs])))
    by_run: dict[int, list[RunItem]] = {}
    for item in items:
        by_run.setdefault(item.run_id, []).append(item)
    return [RunSummary(**summary_of(r, counts_of(by_run.get(r.id, [])))) for r in runs]


@router.get("/runs/{run_id}", response_model=RunOut)
def get_run(run_id: int, session: SessionDep, _: ReviewerDep) -> RunOut:
    """The checklist (every item, with the planner's reasons), progress and matrix rows."""
    if session.get(Run, run_id) is None:
        raise ApiError(404, "run_not_found", f"No run {run_id}")
    return run_out(session, run_id)


# ---------------------------------------------------------------------------------------------
# Worker endpoints
# ---------------------------------------------------------------------------------------------


class PlanItemIn(BaseModel):
    requirement_id: int
    include: bool
    reason: str = Field(default="", max_length=2000)


class PlanIn(BaseModel):
    items: list[PlanItemIn] = Field(default=[], max_length=1000)
    error_code: str | None = Field(default=None, max_length=100)  # planning failed


class PlanResult(BaseModel):
    run_id: int
    status: str
    stored: bool  # false: the run was no longer planning (late or duplicate job), nothing changed
    dropped_requirement_ids: list[int]  # not in the library, or repeated


@internal_router.put("/runs/{run_id}/plan", response_model=PlanResult)
def save_plan(run_id: int, body: PlanIn, session: SessionDep) -> PlanResult:
    """The planner's proposal becomes the checklist. A late or duplicate result never replaces a
    plan already stored, nor a checklist the reviewer approved."""
    run = lock_run(session, run_id)
    if run.status != "planning":
        logger.warning("plan for run_id=%s ignored: run is %s", run_id, run.status)
        session.commit()  # releases the lock
        return PlanResult(
            run_id=run_id, status=run.status, stored=False, dropped_requirement_ids=[]
        )

    proposed = [p.requirement_id for p in body.items]
    known = set(session.scalars(select(Requirement.id).where(Requirement.id.in_(proposed))))
    seen: set[int] = set()
    dropped = []
    for p in body.items:
        if p.requirement_id not in known or p.requirement_id in seen:
            dropped.append(p.requirement_id)  # never trust an id from the LLM
            continue
        seen.add(p.requirement_id)
        session.add(
            RunItem(
                run_id=run_id,
                requirement_id=p.requirement_id,
                included=p.include,
                planner_reason=p.reason.strip() or None,
            )
        )
    run.status, run.error_code = "plan_ready", body.error_code
    session.commit()
    logger.info(
        "plan saved run_id=%s items=%s dropped=%s error_code=%s",
        run_id,
        len(seen),
        dropped,
        body.error_code,
    )
    return PlanResult(
        run_id=run_id, status=run.status, stored=True, dropped_requirement_ids=dropped
    )


class FailureIn(BaseModel):
    error_code: str = Field(min_length=1, max_length=100)


class ItemState(BaseModel):
    run_item_id: int
    job_status: str
    run_status: str


@internal_router.post("/run-items/{run_item_id}/failure", response_model=ItemState)
def report_failure(run_item_id: int, body: FailureIn, session: SessionDep) -> ItemState:
    """The worker's last attempt failed. A finished item (done, or already failed) is kept."""
    item = session.get(RunItem, run_item_id)
    if item is None:
        raise ApiError(404, "run_item_not_found", f"No run item {run_item_id}")
    run = lock_run(session, item.run_id)
    item = session.get(RunItem, run_item_id, with_for_update=True, populate_existing=True)
    if item.job_status in ("done", "failed"):
        logger.warning(
            "failure of run_item_id=%s ignored: item is %s", run_item_id, item.job_status
        )
    else:
        item.job_status, item.error_code = "failed", body.error_code
        refresh_run_status(session, run)
        logger.info("run_item_id=%s failed error_code=%s", run_item_id, body.error_code)
    session.commit()
    return ItemState(run_item_id=run_item_id, job_status=item.job_status, run_status=run.status)
