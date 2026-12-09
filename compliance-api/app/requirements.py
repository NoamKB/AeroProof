"""Requirement library: import from CSV/XLSX, and list (FR-2, decisions D5, D6, api.md #2-#3)."""

import csv
import io
import re
import zipfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, UploadFile
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.auth import require_reviewer
from app.db import get_session
from app.errors import ApiError
from app.models import Requirement

router = APIRouter(dependencies=[Depends(require_reviewer)])
SessionDep = Annotated[Session, Depends(get_session)]

REQUIRED_HEADERS = ("ref", "topic", "text")
HEBREW_LETTER = re.compile(r"[א-ת]")
MAX_ERRORS_SHOWN = 10


class RequirementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)  # build it from a Requirement row

    id: int
    ref: str
    topic: str
    text: str
    language: str


class ImportResult(BaseModel):
    total: int
    created: int
    skipped: int  # ref already in the library: never updated (D5)


def detect_language(text: str) -> str:
    return "he" if HEBREW_LETTER.search(text) else "en"


def read_rows(filename: str, content: bytes) -> list[list]:
    """All rows of the file, header first, as lists of cell values."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        try:
            text = content.decode("utf-8-sig")  # utf-8-sig: drops the BOM Excel adds
        except UnicodeDecodeError:
            raise ApiError(422, "invalid_file", "CSV must be UTF-8 (Excel: CSV UTF-8)") from None
        return list(csv.reader(io.StringIO(text)))
    if suffix == ".xlsx":
        try:
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except (InvalidFileException, zipfile.BadZipFile, KeyError, ValueError, OSError):
            raise ApiError(422, "invalid_file", "Not a readable XLSX file") from None
        return [list(row) for row in workbook.worksheets[0].iter_rows(values_only=True)]
    raise ApiError(415, "unsupported_file_type", "Upload a .csv or .xlsx file")


def parse_requirements(rows: list[list]) -> list[dict]:
    """Validate every row; raise 422 listing all problems, so nothing is half-imported (D6)."""
    if not rows:
        raise ApiError(422, "invalid_file", "The file is empty")
    headers = [str(h or "").strip().lower() for h in rows[0]]
    missing = [h for h in REQUIRED_HEADERS if h not in headers]
    if missing:
        raise ApiError(422, "invalid_file", f"Missing columns: {', '.join(missing)}")
    column = {name: headers.index(name) for name in REQUIRED_HEADERS}

    requirements, errors, first_row_of_ref = [], [], {}
    for row_number, row in enumerate(rows[1:], start=2):  # spreadsheet numbering: header is 1
        cells = {name: row[i] if i < len(row) else None for name, i in column.items()}
        values = {name: str(v).strip() if v is not None else "" for name, v in cells.items()}
        if not any(values.values()):
            continue  # blank line
        empty = [name for name, value in values.items() if not value]
        if empty:
            errors.append(f"row {row_number}: missing {', '.join(empty)}")
            continue
        ref = values["ref"]
        if ref in first_row_of_ref:
            errors.append(f"row {row_number}: ref '{ref}' repeats row {first_row_of_ref[ref]}")
            continue
        first_row_of_ref[ref] = row_number
        requirements.append({**values, "language": detect_language(values["text"])})

    if errors:
        shown = errors[:MAX_ERRORS_SHOWN]
        more = f" (and {len(errors) - len(shown)} more)" if len(errors) > len(shown) else ""
        raise ApiError(422, "invalid_file", "; ".join(shown) + more)
    if not requirements:
        raise ApiError(422, "invalid_file", "No requirement rows")
    return requirements


@router.post("/requirements/import", response_model=ImportResult)
def import_requirements(file: UploadFile, session: SessionDep) -> ImportResult:
    requirements = parse_requirements(read_rows(file.filename or "", file.file.read()))

    # One statement: insert new refs, skip existing ones. ON CONFLICT also covers two imports
    # running at once. RETURNING lists only the rows actually inserted.
    statement = (
        insert(Requirement)
        .values(requirements)
        .on_conflict_do_nothing(index_elements=["ref"])
        .returning(Requirement.id)
    )
    created = len(session.execute(statement).all())
    session.commit()
    return ImportResult(
        total=len(requirements), created=created, skipped=len(requirements) - created
    )


@router.get("/requirements", response_model=list[RequirementOut])
def list_requirements(session: SessionDep):
    return session.scalars(select(Requirement).order_by(Requirement.id)).all()
