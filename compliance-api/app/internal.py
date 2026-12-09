"""Endpoints for ai-worker only, protected by the service token (docs/api.md #7-#8, decisions R17).

The worker has no S3 or DB access: it gets files through presigned URLs and reports back here.
"""

import logging
from typing import Annotated, Literal

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends
from pydantic import BaseModel, model_validator
from sqlalchemy.orm import Session

from app.auth import require_service
from app.aws import s3_client
from app.config import get_settings
from app.db import get_session
from app.documents import DocumentOut
from app.errors import ApiError
from app.models import Document

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal", dependencies=[Depends(require_service)])
SessionDep = Annotated[Session, Depends(get_session)]

DOWNLOAD_URL_SECONDS = 15 * 60

FINAL_STATUSES = {"ready", "failed"}
ALLOWED_STEPS = {
    ("queued", "processing"),
    ("processing", "ready"),
    ("processing", "failed"),
    ("queued", "failed"),  # e.g. the download failed on the last attempt
}


def get_document_or_404(session: Session, document_id: int, lock: bool = False) -> Document:
    document = session.get(Document, document_id, with_for_update=lock)
    if document is None:
        raise ApiError(404, "document_not_found", f"No document {document_id}")
    return document


class DownloadUrl(BaseModel):
    url: str
    expires_in: int  # seconds


@router.get("/documents/{document_id}/download-url", response_model=DownloadUrl)
def download_url(document_id: int, session: SessionDep) -> DownloadUrl:
    document = get_document_or_404(session, document_id)
    try:
        # Signed locally with the API's credentials: no call to AWS, the URL is checked by S3
        url = s3_client().generate_presigned_url(
            "get_object",
            Params={"Bucket": get_settings().s3_bucket, "Key": document.s3_key},
            ExpiresIn=DOWNLOAD_URL_SECONDS,
        )
    except (BotoCoreError, ClientError):
        logger.exception("could not sign download URL document_id=%s", document_id)
        raise ApiError(503, "service_unavailable", "Could not create a download URL") from None
    return DownloadUrl(url=url, expires_in=DOWNLOAD_URL_SECONDS)


class StatusUpdate(BaseModel):
    status: Literal["processing", "ready", "failed"]  # queued is set by the API only
    error_code: str | None = None

    @model_validator(mode="after")
    def failed_needs_a_reason(self):
        if self.status == "failed" and not self.error_code:
            raise ValueError("error_code is required when status is failed")
        return self


@router.put("/documents/{document_id}/status", response_model=DocumentOut)
def update_status(document_id: int, update: StatusUpdate, session: SessionDep) -> DocumentOut:
    """Move a document forward. Answers with the status now stored; the worker compares it with
    what it sent to see whether another delivery of the same job already finished."""
    # FOR UPDATE: two reports for the same document are applied one after the other
    document = get_document_or_404(session, document_id, lock=True)
    current, new = document.status, update.status

    if new == current:
        pass  # a redelivered job repeating its report: nothing to do
    elif current in FINAL_STATUSES:
        # A stale or duplicate job: a final status is never overwritten
        logger.warning(
            "ignored status %s for document_id=%s: already %s", new, document_id, current
        )
    elif (current, new) in ALLOWED_STEPS:
        document.status = new
        document.error_code = update.error_code if new == "failed" else None
        logger.info("document_id=%s status %s -> %s", document_id, current, new)
    else:
        raise ApiError(
            409,
            "invalid_status_transition",
            f"Cannot go from {current} to {new}",
            details={"status": current},
        )

    session.commit()  # also releases the row lock
    return DocumentOut.model_validate(document)
