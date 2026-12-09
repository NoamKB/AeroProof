"""Shared test fixtures.

`docx_builder` makes synthetic DOCX files with real Word auto-numbering (word/numbering.xml),
so the parser is tested on the same structures as the real manuals (M0 findings) without any
real manual text in Git.
"""

import io

import docx
import pytest
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

# The outline of the real manuals (M0 finding 3): chapter, section, then a. i. (A) I. and bullets
OUTLINE = [
    ("decimal", "%1."),
    ("decimal", "%1.%2"),
    ("lowerLetter", "%3."),
    ("lowerRoman", "%4."),
    ("upperLetter", "(%5)"),
    ("upperRoman", "%6."),
    ("bullet", "•"),
]


class DocxBuilder:
    def __init__(self):
        self.document = docx.Document()
        self.next_id = 100

    def numbered_list(self, levels=OUTLINE, start: int | None = 0) -> int:
        """Add a list definition; returns its numId. start=None: no w:start (means 0)."""
        list_id = self.next_id
        self.next_id += 1
        lvls = ""
        for i, (fmt, text) in enumerate(levels):
            level_start = start if i == 0 else 1  # sub-levels start at 1 (a., i., ...)
            start_xml = f'<w:start w:val="{level_start}"/>' if level_start is not None else ""
            lvls += (
                f'<w:lvl w:ilvl="{i}">{start_xml}'
                f'<w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/></w:lvl>'
            )
        numbering = self.document.part.numbering_part.element
        abstract = parse_xml(
            f'<w:abstractNum {nsdecls("w")} w:abstractNumId="{list_id}">{lvls}</w:abstractNum>'
        )
        first_num = numbering.find(qn("w:num"))
        if first_num is not None:
            first_num.addprevious(abstract)  # the schema wants every abstractNum first
        else:
            numbering.append(abstract)
        numbering.append(
            parse_xml(
                f'<w:num {nsdecls("w")} w:numId="{list_id}">'
                f'<w:abstractNumId w:val="{list_id}"/></w:num>'
            )
        )
        return list_id

    def paragraph(self, text: str, list_id: int | None = None, level: int = 0, style=None):
        if style is None and list_id is not None and level <= 1:
            style = f"Heading {level + 1}"
        paragraph = self.document.add_paragraph(text, style=style)
        if list_id is not None:
            num_pr = parse_xml(
                f'<w:numPr {nsdecls("w")}><w:ilvl w:val="{level}"/>'
                f'<w:numId w:val="{list_id}"/></w:numPr>'
            )
            paragraph._p.get_or_add_pPr().append(num_pr)
        return paragraph

    def table(self, rows: list[list[str]], merge_first_row: bool = False):
        table = self.document.add_table(rows=len(rows), cols=len(rows[0]))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
        if merge_first_row:  # one cell across the whole first row (gridSpan)
            table.cell(0, 0).merge(table.cell(0, len(rows[0]) - 1))
        return table

    def bytes(self) -> bytes:
        out = io.BytesIO()
        self.document.save(out)
        return out.getvalue()


@pytest.fixture
def docx_builder():
    return DocxBuilder


def build_pdf(pages: list[list[str]]) -> bytes:
    """A minimal valid PDF: one page per item, each line of text drawn with Helvetica.
    An empty list makes a page without text (like a scanned page)."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 "
               "/BaseFont /Helvetica >>"]  # fmt: skip
    kids = []
    for lines in pages:
        drawing = "".join(f"({line}) Tj 0 -14 Td " for line in lines)
        stream = f"BT /F1 12 Tf 72 720 Td {drawing}ET"
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        content_id = len(objects)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        )
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"

    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


@pytest.fixture
def pdf_builder():
    return build_pdf
