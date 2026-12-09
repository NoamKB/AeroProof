"""Requirement import (CSV / XLSX) and listing. Synthetic data only (CLAUDE.md)."""

import io

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.main import app

CSV_TWO_ROWS = (
    "ref,topic,text\n"
    "TR-1,Training,The operator shall run recurrent training every 12 months.\n"
    "TR-2,הדרכה,המפעיל יקיים הדרכה חוזרת אחת לשנה.\n"
)


def import_file(api, content: bytes, filename: str = "library.csv"):
    return api.post("/requirements/import", files={"file": (filename, content)})


def test_csv_import_creates_rows_and_detects_language(api):
    # utf-8-sig: Excel's "CSV UTF-8" starts with a byte-order mark
    response = import_file(api, CSV_TWO_ROWS.encode("utf-8-sig"))

    assert response.status_code == 200
    assert response.json() == {"total": 2, "created": 2, "skipped": 0}
    listed = api.get("/requirements").json()
    assert [(r["ref"], r["language"]) for r in listed] == [("TR-1", "en"), ("TR-2", "he")]


def test_reimport_skips_existing_refs_and_never_updates_them(api):
    import_file(api, CSV_TWO_ROWS.encode())
    changed = CSV_TWO_ROWS.replace("every 12 months", "every 6 months") + "TR-3,Records,New one.\n"

    response = import_file(api, changed.encode())

    assert response.json() == {"total": 3, "created": 1, "skipped": 2}
    texts = {r["ref"]: r["text"] for r in api.get("/requirements").json()}
    assert "every 12 months" in texts["TR-1"]  # D5: existing requirement unchanged


def test_xlsx_import_with_any_header_case_and_extra_columns(api):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Ref", "TOPIC", "Text", "Notes"])
    sheet.append(["TR-1", "Training", "Recurrent training every 12 months.", "ignored"])
    sheet.append([None, None, None, None])  # blank line
    buffer = io.BytesIO()
    workbook.save(buffer)

    response = import_file(api, buffer.getvalue(), "library.xlsx")

    assert response.json() == {"total": 1, "created": 1, "skipped": 0}


def test_invalid_rows_reject_the_whole_file_with_row_numbers(api):
    content = (
        "ref,topic,text\n"
        "TR-1,Training,Valid row.\n"
        "TR-2,Training,\n"  # row 3: no text
        "TR-1,Training,Repeated ref.\n"  # row 4: repeats row 2
    )

    response = import_file(api, content.encode())

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_file"
    assert "row 3: missing text" in error["message"]
    assert "row 4: ref 'TR-1' repeats row 2" in error["message"]
    assert api.get("/requirements").json() == []  # nothing half-imported


def test_missing_column_is_rejected(api):
    response = import_file(api, b"ref,text\nTR-1,Some text.\n")

    assert response.status_code == 422
    assert response.json()["error"]["message"] == "Missing columns: topic"


def test_other_file_types_are_rejected(api):
    response = import_file(api, b"ref,topic,text\n", "library.txt")

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_file_type"


def test_broken_xlsx_is_rejected(api):
    response = import_file(api, b"this is not a spreadsheet", "library.xlsx")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_file"


def test_requirements_need_a_login():
    response = TestClient(app).get("/requirements")  # no token, no override

    assert response.status_code == 401
