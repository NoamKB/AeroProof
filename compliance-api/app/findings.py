"""Findings: what the agent proposes, checked and decided here (spec §5 guardrails, decisions A5,
A9, A10).

The worker sends obligations with labels and quotes. compliance-api keeps only the quotes that
appear in their cited chunk, turns an obligation left without evidence into not_found, and
derives the finding's status from the labels. The LLM never sets the status.

POST /internal/run-items/{id}/finding stores the result and marks the run item done: one finding
per run item, replaced when a redelivered job sends it again (idempotent), never once a reviewer
has acted on it (M5 D2).
"""

import logging
import re
import unicodedata
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.auth import require_service
from app.db import get_session
from app.errors import ApiError
from app.models import Chunk, Document, Evidence, Finding, RunItem
from app.runs import lock_run, refresh_run_status

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal", dependencies=[Depends(require_service)])
SessionDep = Annotated[Session, Depends(get_session)]

Label = Literal["covered", "contradicted", "not_found"]

# Characters an LLM (or a keyboard) writes differently from the manual. Applied to both sides.
EQUIVALENT = str.maketrans(
    {
        "\u05f4": '"',  # Hebrew gershayim ״
        "\u201c": '"',  # “
        "\u201d": '"',  # ”
        "\u201e": '"',  # „
        "\u05f3": "'",  # Hebrew geresh ׳
        "\u2018": "'",  # ‘
        "\u2019": "'",  # ’
        "\u05be": "-",  # Hebrew maqaf ־
        "\u2010": "-",  # hyphen
        "\u2011": "-",  # non-breaking hyphen
        "\u2013": "-",  # en dash
        "\u2014": "-",  # em dash
    }
)
WHITESPACE = re.compile(r"\s+")  # str patterns match Unicode spaces too (no-break, thin...)


def is_hebrew_mark(char: str) -> bool:
    """Nikud and cantillation (U+0591-U+05C7, nonspacing marks only: maqaf is punctuation)."""
    return "\u0591" <= char <= "\u05c7" and unicodedata.category(char) == "Mn"


def normalize(text: str) -> str:
    text = text.translate(EQUIVALENT)
    # Cf = invisible format characters: RLM/LRM and bidi controls from PDF extraction, soft hyphen
    text = "".join(c for c in text if not is_hebrew_mark(c) and unicodedata.category(c) != "Cf")
    return WHITESPACE.sub(" ", text).strip()


def quote_in_chunk(quote: str, chunk_text: str) -> bool:
    quote = normalize(quote)
    return bool(quote) and quote in normalize(chunk_text)


class QuoteIn(BaseModel):
    chunk_id: int
    quote: str = Field(min_length=1, max_length=2000)


class ObligationIn(BaseModel):
    text: str = Field(min_length=1)  # the duty, as the agent decomposed it
    label: Label
    quotes: list[QuoteIn] = []
    queries: list[str] = []  # searches tried for it (traceability, spec §7)


class DroppedQuote(BaseModel):
    obligation_idx: int
    chunk_id: int
    quote: str
    reason: Literal["chunk_not_found", "not_in_chunk"]


def verify(
    obligations: list[ObligationIn], chunk_texts: dict[int, str]
) -> tuple[list[ObligationIn], list[DroppedQuote]]:
    """Keep only quotes found in their cited chunk (`chunk_texts`: chunk_id → text). A covered or
    contradicted obligation left without any quote becomes not_found (A10)."""
    verified: list[ObligationIn] = []
    dropped: list[DroppedQuote] = []
    for idx, obligation in enumerate(obligations):
        kept = []
        for q in obligation.quotes:
            text = chunk_texts.get(q.chunk_id)
            if text is None:
                reason = "chunk_not_found"
            elif quote_in_chunk(q.quote, text):
                kept.append(q)
                continue
            else:
                reason = "not_in_chunk"
            dropped.append(
                DroppedQuote(obligation_idx=idx, chunk_id=q.chunk_id, quote=q.quote, reason=reason)
            )
        label = obligation.label if kept or obligation.label == "not_found" else "not_found"
        verified.append(obligation.model_copy(update={"quotes": kept, "label": label}))
    return verified, dropped


def derive_status(labels: list[Label]) -> str:
    """Decisions A9, in this order."""
    if "contradicted" in labels:
        return "possibly_non_compliant"
    if labels and all(label == "covered" for label in labels):
        return "covered"
    if "covered" not in labels:
        return "no_evidence_found"
    return "partial"


# ---------------------------------------------------------------------------------------------
# POST /internal/run-items/{id}/finding
# ---------------------------------------------------------------------------------------------


class FindingIn(BaseModel):
    obligations: list[ObligationIn] = Field(min_length=1)
    rationale: str = Field(min_length=1)
    suggested_fix: str | None = None
    model: str = Field(min_length=1)
    prompt_version: str = Field(min_length=1)
    trace_id: str | None = None


class FindingOut(BaseModel):
    id: int
    run_item_id: int
    ai_status: str
    obligations: list[dict]  # as stored: verified quotes, proposed_label, dropped_quotes
    rationale: str
    suggested_fix: str | None
    model: str
    prompt_version: str
    trace_id: str | None
    review_status: str
    updated: bool  # false: already reviewed, the stored finding was kept (D2)
    dropped_quotes: list[DroppedQuote]  # this call's drops, for the worker's trace (A10)


def stored_obligations(
    proposed: list[ObligationIn], verified: list[ObligationIn], dropped: list[DroppedQuote]
) -> list[dict]:
    """The JSONB form. proposed_label and dropped_quotes keep what the agent claimed next to
    what was verified: the reviewer sees why a label changed, M6 counts the drops."""
    return [
        {
            **after.model_dump(),
            "proposed_label": before.label,
            "dropped_quotes": [d.model_dump() for d in dropped if d.obligation_idx == idx],
        }
        for idx, (before, after) in enumerate(zip(proposed, verified, strict=True))
    ]


def finding_out(finding: Finding, updated: bool, dropped: list[DroppedQuote]) -> FindingOut:
    return FindingOut(
        id=finding.id,
        run_item_id=finding.run_item_id,
        ai_status=finding.ai_status,
        obligations=finding.obligations,
        rationale=finding.rationale,
        suggested_fix=finding.suggested_fix,
        model=finding.model,
        prompt_version=finding.prompt_version,
        trace_id=finding.trace_id,
        review_status=finding.review_status,
        updated=updated,
        dropped_quotes=dropped,
    )


@router.post("/run-items/{run_item_id}/finding", response_model=FindingOut)
def save_finding(run_item_id: int, body: FindingIn, session: SessionDep) -> FindingOut:
    run_item = session.get(RunItem, run_item_id)
    if run_item is None:
        raise ApiError(404, "run_item_not_found", f"No run item {run_item_id}")
    # Locks in the order every run change uses (runs.py): the run, the item, then the finding.
    # Two deliveries of the same job save one after the other, never both inserting; a review
    # (which locks the finding) and a late delivery never interleave
    run = lock_run(session, run_item.run_id)
    run_item = session.get(RunItem, run_item_id, with_for_update=True, populate_existing=True)
    finding = session.scalar(
        select(Finding).where(Finding.run_item_id == run_item_id).with_for_update()
    )
    if finding is not None and finding.review_status != "pending":
        # A late or duplicate job must not overwrite a reviewer's decision
        logger.warning("finding of run_item_id=%s already reviewed; kept", run_item_id)
        session.commit()  # releases the lock
        return finding_out(finding, updated=False, dropped=[])

    cited = {q.chunk_id for o in body.obligations for q in o.quotes}
    # Only chunks of ready documents count as evidence: never trust a chunk id from the LLM.
    # Any other id is missing from chunk_texts, so verify() drops its quote (chunk_not_found)
    rows = session.execute(
        select(Chunk.id, Chunk.text)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.id.in_(cited), Document.status == "ready")
    )
    chunk_texts = {chunk_id: text for chunk_id, text in rows}
    verified, dropped = verify(body.obligations, chunk_texts)

    if finding is None:
        finding = Finding(run_item_id=run_item_id)
        session.add(finding)
    finding.ai_status = derive_status([o.label for o in verified])
    finding.obligations = stored_obligations(body.obligations, verified, dropped)
    finding.rationale = body.rationale
    finding.suggested_fix = body.suggested_fix
    finding.model = body.model
    finding.prompt_version = body.prompt_version
    finding.trace_id = body.trace_id
    session.flush()  # a new finding gets its id

    # Replace, never append: a redelivered job leaves exactly one set of evidence
    session.execute(delete(Evidence).where(Evidence.finding_id == finding.id))
    session.add_all(
        Evidence(finding_id=finding.id, chunk_id=q.chunk_id, obligation_idx=idx, quote=q.quote)
        for idx, o in enumerate(verified)
        for q in o.quotes
    )
    # A result is final for the item, even after a failure report (a retried job came back)
    run_item.job_status, run_item.error_code = "done", None
    refresh_run_status(session, run)
    session.commit()
    logger.info(
        "finding saved run_item_id=%s ai_status=%s dropped_quotes=%s",
        run_item_id,
        finding.ai_status,
        len(dropped),
    )
    return finding_out(finding, updated=True, dropped=dropped)
