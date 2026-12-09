"""PDF parser: text per page with the page number; a PDF without text fails (no OCR)."""

import pytest

from worker.errors import JobFailed
from worker.ingest.pdf_parser import parse_pdf


def test_text_is_read_page_by_page(pdf_builder):
    content = pdf_builder([["Operations specifications", "Area of operation"], ["Page two"]])

    blocks = parse_pdf(content)

    assert [(b.path, b.page, b.text) for b in blocks] == [
        (("page 1",), 1, "Operations specifications"),
        (("page 1",), 1, "Area of operation"),
        (("page 2",), 2, "Page two"),
    ]


def test_a_pdf_without_text_fails_as_no_extractable_text(pdf_builder):
    # M0 finding 11: the AOC is a scan, 0 characters of text (spec §6)
    with pytest.raises(JobFailed) as error:
        parse_pdf(pdf_builder([[]]))

    assert error.value.error_code == "no_extractable_text"


def test_a_file_that_is_not_a_pdf_fails():
    with pytest.raises(JobFailed) as error:
        parse_pdf(b"%PDF-1.7 synthetic but not a real PDF")

    assert error.value.error_code == "unreadable_file"
