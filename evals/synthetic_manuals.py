"""Write two small synthetic manuals (OM-A, OM-D) as DOCX files with real Word auto-numbering.

All text is invented for AeroProof: no real manual text (CLAUDE.md hard rules). The structure
mirrors the M0 findings on the real manuals: front matter, chapters from 0 (OM-A) and from 1
(OM-D), items a. i. (A), a table, typed cross-references between the manuals, one Hebrew item.
Used by the M3 retrieval check (evals/retrieval_check.py), the local end-to-end run and the AWS
check (docs/runbook.md). Not the M4 evaluation dataset.

Usage (from the repo root; python-docx comes with the worker's environment):
  uv run --project ai-worker python evals/synthetic_manuals.py <output folder>
"""

import sys
from pathlib import Path

import docx
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

OUTLINE = [
    ("decimal", "%1."),
    ("decimal", "%1.%2"),
    ("lowerLetter", "%3."),
    ("lowerRoman", "%4."),
    ("upperLetter", "(%5)"),
]

# (level, text) per numbered paragraph; level None = unnumbered text; a list = a table
OM_A = [
    (0, "Administration"),
    (1, "Amendments"),
    (2, "Amendments to this manual are approved by the Quality Manager before distribution."),
    (2, "Each holder inserts an amendment within 7 days of receiving it."),
    (0, "Organisation"),
    (1, "Responsibilities"),
    (
        2,
        "The Accountable Manager ensures that all operations can be financed and carried out "
        "to the standard required by the Authority.",
    ),
    (2, "The Nominated Person Flight Operations supervises crew scheduling and flight safety."),
    (0, "Operating Procedures"),
    (1, "Flight Preparation"),
    (None, "The commander completes flight preparation before every flight."),
    (2, "Fuel policy."),
    (
        3,
        "Final reserve fuel is sufficient for 30 minutes of flight at holding speed at 1,500 ft "
        "above the destination aerodrome.",
    ),
    (3, "Contingency fuel is 5% of the planned trip fuel."),
    (4, "Contingency fuel is never less than the fuel for 5 minutes of holding."),
    ([["Phase", "Minimum fuel"], ["Taxi", "200 kg"], ["Final reserve", "30 min holding"]]),
    (2, "Weather minima for the destination are checked against the latest forecast."),
    (1, "Night Operations"),
    (
        2,
        "Night vision goggles (NVG) are used only by crews who completed NVG training, see "
        "Part D 3.2.a.",
    ),
    (2, "Before a night flight the commander checks that all cockpit lighting is NVG compatible."),
    (1, "Low Visibility Operations"),
    (
        2,
        "A low visibility take-off (LVTO) with a runway visual range (RVR) below 400 m needs "
        "an approved runway and trained crews, see paragraph 2.2.b.",
    ),
    (0, "Records"),
    (1, "Retention of Flight Documents"),
    (2, "Journey logs are retained for 24 months after the flight."),
    (2, "Fuel records are retained for 3 months, see Part A 2.1.a."),
]

OM_D = [
    (0, "Training Programmes"),
    (1, "Initial Training"),
    (2, "A new pilot completes the operator conversion course before line flying."),
    (0, "Line Training"),
    (1, "Line Checks"),
    (2, "Each pilot completes a line check every 12 months."),
    (0, "Recurrent Training"),
    (1, "Simulator Training"),
    (2, "Each pilot completes two simulator sessions every 12 months."),
    (1, "NVG Training"),
    (2, "Initial NVG training consists of 4 hours of ground school and 3 training flights."),
    (2, "Recurrent NVG training takes place every 12 months, see Part A 2.2.a."),
    (1, "Crew Resource Management"),
    (2, "הדרכת ניהול משאבי צוות (CRM) מתקיימת פעם בשנה לכל אנשי הצוות."),
]


def add_outline(document, start: int) -> int:
    numbering = document.part.numbering_part.element
    list_id = 900 + start
    levels = "".join(
        f'<w:lvl w:ilvl="{i}"><w:start w:val="{start if i == 0 else 1}"/>'
        f'<w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/></w:lvl>'
        for i, (fmt, text) in enumerate(OUTLINE)
    )
    abstract = f'<w:abstractNum {nsdecls("w")} w:abstractNumId="{list_id}">{levels}</w:abstractNum>'
    numbering.find(qn("w:num")).addprevious(parse_xml(abstract))
    numbering.append(
        parse_xml(
            f'<w:num {nsdecls("w")} w:numId="{list_id}">'
            f'<w:abstractNumId w:val="{list_id}"/></w:num>'
        )
    )
    return list_id


def write_manual(path: Path, title: str, content: list, chapter_start: int) -> None:
    document = docx.Document()
    list_id = add_outline(document, chapter_start)
    # Front matter (skipped by ingestion, decisions A15)
    document.add_paragraph(f"{title} - synthetic manual for AeroProof tests", style="Title")
    document.add_paragraph("Approval page: approved for test use only.")
    table = document.add_table(rows=2, cols=2)
    for r, row in enumerate([["Revision", "Date"], ["01", "2026-12-09"]]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    for item in content:
        if isinstance(item, list):
            table = document.add_table(rows=len(item), cols=len(item[0]))
            for r, row in enumerate(item):
                for c, value in enumerate(row):
                    table.cell(r, c).text = value
            continue
        level, text = item
        if level is None:
            document.add_paragraph(text)
            continue
        style = f"Heading {level + 1}" if level <= 1 else None
        paragraph = document.add_paragraph(text, style=style)
        num_pr = parse_xml(
            f'<w:numPr {nsdecls("w")}><w:ilvl w:val="{level}"/>'
            f'<w:numId w:val="{list_id}"/></w:numPr>'
        )
        paragraph._p.get_or_add_pPr().append(num_pr)
    document.save(path)


def main() -> None:
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    write_manual(folder / "synthetic-om-a.docx", "OM-A", OM_A, chapter_start=0)
    write_manual(folder / "synthetic-om-d.docx", "OM-D", OM_D, chapter_start=1)
    print(f"written: {folder / 'synthetic-om-a.docx'}, {folder / 'synthetic-om-d.docx'}")


if __name__ == "__main__":
    main()
