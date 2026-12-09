"""Manual upload and listing (FR-3, docs/api.md #4-#6, decisions R17, R18)."""

import hashlib
import logging
from datetime import datetime
from pathlib import Path
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, Form, UploadFile
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import require_reviewer
from app.aws import s3_client, send_job
from app.config import get_settings
from app.db import get_session
from app.errors import ApiError
from app.models import Document

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(require_reviewer)])
SessionDep = Annotated[Session, Depends(get_session)]

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # FR-3
CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
AWS_ERRORS = (BotoCoreError, ClientError)


class DocumentOut(BaseModel):
    """What clients see of a document: never s3_key or sha256 (internal details)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    doc_type: str | None
    language: str | None
    status: str
    error_code: str | None
    created_at: datetime


def find_by_sha256(session: Session, sha256: str) -> Document | None:
    return session.scalars(select(Document).where(Document.sha256 == sha256)).one_or_none()


def duplicate(document: Document) -> ApiError:
    return ApiError(
        409,
        "duplicate_document",
        "This file was already uploaded",
        details={"document_id": document.id},
    )


def enqueue_ingest(session: Session, document: Document) -> None:
    """Send the ingest job. If SQS fails, the document becomes failed, so it can be retried
    by uploading the same file again (R18) instead of staying queued forever."""
    try:
        send_job("ingest_document", {"document_id": document.id})
    except AWS_ERRORS:
        logger.exception("could not send ingest job document_id=%s", document.id)
        document.status = "failed"
        document.error_code = "enqueue_failed"
        session.commit()
        raise ApiError(
            503,
            "service_unavailable",
            "Could not queue the document; upload the same file again to retry",
            details={"document_id": document.id},
        ) from None


def store_file(session: Session, document: Document, content: bytes) -> None:
    """Put the file in S3 under the document's key. On failure: roll back, 503."""
    try:
        s3_client().put_object(
            Bucket=get_settings().s3_bucket,
            Key=document.s3_key,
            Body=content,
            ContentType=CONTENT_TYPES[Path(document.s3_key).suffix],
        )
    except AWS_ERRORS:
        logger.exception("could not store file in S3 sha256=%s", document.sha256)
        session.rollback()  # no new row without its file
        raise ApiError(503, "service_unavailable", "Could not store the file; try again") from None


@router.post("/documents", status_code=202, response_model=DocumentOut)
def upload_document(
    file: UploadFile,
    doc_type: Annotated[str, Form()],
    session: SessionDep,
    title: Annotated[str | None, Form()] = None,
) -> DocumentOut:
    filename = file.filename or ""
    suffix = Path(filename).suffix.lower()
    if suffix not in CONTENT_TYPES:
        raise ApiError(415, "unsupported_file_type", "Upload a .pdf or .docx file")
    content = file.file.read(MAX_UPLOAD_BYTES + 1)  # one byte more is enough to know it is too big
    if len(content) > MAX_UPLOAD_BYTES:
        raise ApiError(413, "file_too_large", "The file is larger than 20 MB")
    if not content:
        raise ApiError(422, "validation_error", "The file is empty")
    if not doc_type.strip():
        raise ApiError(422, "validation_error", "doc_type is required")
    sha256 = hashlib.sha256(content).hexdigest()

    # Same file again: retry it if it failed (R18), otherwise 409
    existing = find_by_sha256(session, sha256)
    if existing is not None:
        if existing.status != "failed":
            raise duplicate(existing)
        store_file(session, existing, content)  # again: the retry must not depend on the old copy
        existing.status, existing.error_code = "queued", None
        session.commit()
        logger.info("failed document re-queued document_id=%s", existing.id)
        enqueue_ingest(session, existing)
        return DocumentOut.model_validate(existing)

    document = Document(
        title=(title or "").strip() or filename,
        doc_type=doc_type.strip(),
        s3_key=f"documents/{sha256}{suffix}",  # content-addressed: one object per distinct file
        sha256=sha256,
    )
    session.add(document)
    try:
        # INSERT now, before touching S3: the unique sha256 rejects a duplicate here, even
        # one uploaded at the same moment, and the row gets its id.
        session.flush()
    except IntegrityError:
        session.rollback()
        raise duplicate(find_by_sha256(session, sha256)) from None

    store_file(session, document, content)

    # Commit before sending the job: the worker must find the row when the message arrives
    session.commit()
    enqueue_ingest(session, document)
    return DocumentOut.model_validate(document)


@router.get("/documents", response_model=list[DocumentOut])
def list_documents(session: SessionDep):
    return session.scalars(select(Document).order_by(Document.id)).all()


@router.get("/documents/{document_id}", response_model=DocumentOut)
def get_document(document_id: int, session: SessionDep):
    document = session.get(Document, document_id)
    if document is None:
        raise ApiError(404, "document_not_found", f"No document {document_id}")
    return document
