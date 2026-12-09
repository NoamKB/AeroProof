"""PDF → blocks: text page by page, one block per line, the page as the path ("page 3").

No section detection for PDFs in the MVP (decisions D7): the first corpus is DOCX, and both PDFs
inspected in M0 are out of it. A PDF without text (a scan) fails: OCR is out of scope (spec §6).
"""

import io

from pypdf import PdfReader

from worker.errors import JobFailed
from worker.ingest import Block


def parse_pdf(content: bytes) -> list[Block]:
    try:
        reader = PdfReader(io.BytesIO(content))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception:
        raise JobFailed("the file is not a readable PDF", "unreadable_file") from None

    blocks = []
    for number, page_text in enumerate(pages, start=1):
        path = (f"page {number}",)
        for line in page_text.splitlines():
            text = " ".join(line.split())
            if text:
                blocks.append(Block(path, text, page=number))
    if not blocks:
        raise JobFailed("the PDF has no extractable text (scanned?)", "no_extractable_text")
    return blocks
