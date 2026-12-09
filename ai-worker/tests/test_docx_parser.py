"""DOCX parser: Word numbering rebuilt into full paths (decisions A15), tables, front matter.

Each case mirrors an M0 finding on the real manuals, with synthetic text.
"""

import pytest

from worker.errors import JobFailed
from worker.ingest import join_path
from worker.ingest.docx_parser import parse_docx, render


def paths_and_texts(blocks):
    return [(join_path(b.path), b.text) for b in blocks]


def test_full_hierarchy_down_to_the_deepest_level(docx_builder):
    doc = docx_builder()
    outline = doc.numbered_list(start=0)  # chapters start at 0 (OM-A)
    doc.paragraph("General", outline, 0)
    doc.paragraph("Operating Procedures", outline, 0)
    doc.paragraph("Flight Procedures", outline, 1)
    doc.paragraph("Fuel policy.", outline, 2)
    doc.paragraph("Planning.", outline, 3)
    doc.paragraph("Contingency fuel.", outline, 4)
    doc.paragraph("Minimum quantity.", outline, 5)

    blocks = parse_docx(doc.bytes())

    assert paths_and_texts(blocks) == [
        ("0", "0. General"),
        ("1", "1. Operating Procedures"),
        ("1.1", "1.1 Flight Procedures"),
        ("1.1.a", "a. Fuel policy."),
        ("1.1.a.i", "i. Planning."),
        ("1.1.a.i.(A)", "(A) Contingency fuel."),
        ("1.1.a.i.(A).I", "I. Minimum quantity."),
    ]
    assert [(b.kind, b.title) for b in blocks[:3]] == [
        ("heading", "General"),
        ("heading", "Operating Procedures"),
        ("heading", "Flight Procedures"),
    ]


@pytest.mark.parametrize(
    "start, first_chapter",
    [(0, "0"), (1, "1"), (None, "0")],  # OM-A, OM-D, and no w:start at all (OOXML: 0)
)
def test_chapter_numbers_follow_the_documents_start_value(docx_builder, start, first_chapter):
    doc = docx_builder()
    outline = doc.numbered_list(start=start)
    doc.paragraph("First chapter", outline, 0)

    [block] = parse_docx(doc.bytes())

    assert join_path(block.path) == first_chapter


def test_counters_restart_below_a_level_that_goes_up(docx_builder):
    doc = docx_builder()
    outline = doc.numbered_list(start=1)
    doc.paragraph("Chapter", outline, 0)
    doc.paragraph("Section", outline, 1)
    doc.paragraph("Item a", outline, 2)
    doc.paragraph("Item a.i", outline, 3)
    doc.paragraph("Item a.ii", outline, 3)
    doc.paragraph("Item b", outline, 2)
    doc.paragraph("Item b.i", outline, 3)
    doc.paragraph("Second section", outline, 1)
    doc.paragraph("Item a again", outline, 2)

    paths = [join_path(b.path) for b in parse_docx(doc.bytes())]

    assert paths == ["1", "1.1", "1.1.a", "1.1.a.i", "1.1.a.ii", "1.1.b", "1.1.b.i", "1.2", "1.2.a"]


def test_a_skipped_parent_level_leaves_no_empty_segment(docx_builder):
    # M0: 9 OM-A paragraphs are an "i." directly under a section, with no "a." above it
    doc = docx_builder()
    outline = doc.numbered_list(start=1)
    doc.paragraph("Chapter", outline, 0)
    doc.paragraph("Section", outline, 1)
    doc.paragraph("Roman item without a letter above it", outline, 3)

    blocks = parse_docx(doc.bytes())

    assert join_path(blocks[-1].path) == "1.1.i"


def test_an_empty_numbered_item_is_counted_like_word_does(docx_builder):
    doc = docx_builder()
    outline = doc.numbered_list(start=1)
    doc.paragraph("Chapter", outline, 0)
    doc.paragraph("Section", outline, 1)
    doc.paragraph("Item", outline, 2)
    doc.paragraph("", outline, 2)  # Word shows "b." with nothing after it
    doc.paragraph("Third item", outline, 2)

    blocks = parse_docx(doc.bytes())

    assert paths_and_texts(blocks)[-2:] == [("1.1.a", "a. Item"), ("1.1.c", "c. Third item")]


def test_front_matter_before_the_first_chapter_is_skipped(docx_builder):
    doc = docx_builder()
    outline = doc.numbered_list(start=1)
    doc.paragraph("Approval page: signed by the Authority")
    doc.table([["Revision", "Date"], ["05", "2026-01-01"]])
    doc.paragraph("Table of contents", style="Heading 1")  # not numbered: not a chapter
    doc.paragraph("Chapter", outline, 0)

    blocks = parse_docx(doc.bytes())

    assert paths_and_texts(blocks) == [("1", "1. Chapter")]


def test_unnumbered_text_bullets_and_tables_belong_to_the_current_path(docx_builder):
    doc = docx_builder()
    outline = doc.numbered_list(start=1)
    doc.paragraph("Chapter", outline, 0)
    doc.paragraph("Section", outline, 1)
    doc.paragraph("Item", outline, 2)
    doc.paragraph("Continuation text of the item.")
    doc.paragraph("A bullet point.", outline, 6)
    doc.table([["Phase", "Minimum"], ["Taxi", "200 kg"]])
    doc.paragraph("Next item", outline, 2)

    blocks = parse_docx(doc.bytes())

    assert [(join_path(b.path), b.kind, b.text) for b in blocks[2:]] == [
        ("1.1.a", "paragraph", "a. Item"),
        ("1.1.a", "paragraph", "Continuation text of the item."),
        ("1.1.a", "paragraph", "- A bullet point."),
        ("1.1.a", "table", "Phase | Minimum\nTaxi | 200 kg"),
        ("1.1.b", "paragraph", "b. Next item"),
    ]


def test_a_merged_cell_is_read_once(docx_builder):
    # M0 finding 22: walking row.cells repeats a merged cell's text once per grid column
    doc = docx_builder()
    outline = doc.numbered_list(start=1)
    doc.paragraph("Chapter", outline, 0)
    doc.table([["Header", "", ""], ["a", "b", "c"]], merge_first_row=True)

    table = parse_docx(doc.bytes())[-1]

    assert table.text == "Header\na | b | c"


def test_another_list_keeps_its_label_but_not_the_path(docx_builder):
    # M0 finding 5: a short 1. 2. 3. list inside a section is not a section
    doc = docx_builder()
    outline = doc.numbered_list(start=1)
    steps = doc.numbered_list(levels=[("decimal", "%1.")], start=1)
    doc.paragraph("Chapter", outline, 0)
    doc.paragraph("Section", outline, 1)
    doc.paragraph("First step", steps, 0, style="Normal")
    doc.paragraph("Second step", steps, 0, style="Normal")

    blocks = parse_docx(doc.bytes())

    assert paths_and_texts(blocks)[-2:] == [("1.1", "1. First step"), ("1.1", "2. Second step")]


def test_an_annex_in_its_own_list_gets_its_title_as_path(docx_builder):
    # M0 finding 5: annexes numbered 1., 2. in a separate list would collide with chapters 1, 2
    doc = docx_builder()
    outline = doc.numbered_list(start=1)
    annexes = doc.numbered_list(levels=[("decimal", "%1.")], start=1)
    doc.paragraph("Chapter", outline, 0)
    doc.paragraph("Annex Forms", annexes, 0, style="Heading 1")
    doc.paragraph("Form text.")

    blocks = parse_docx(doc.bytes())

    assert [(b.path, b.kind) for b in blocks[1:]] == [
        (("Annex Forms",), "heading"),
        (("Annex Forms",), "paragraph"),
    ]


def test_hebrew_text_is_kept_in_reading_order(docx_builder):
    # M0 finding 23: DOCX stores Hebrew in reading order; nothing to reverse
    doc = docx_builder()
    outline = doc.numbered_list(start=1)
    doc.paragraph("נהלי טיסה", outline, 0)
    doc.paragraph("על הצוות לבדוק את כמות הדלק לפני ההמראה.")

    blocks = parse_docx(doc.bytes())

    assert paths_and_texts(blocks) == [
        ("1", "1. נהלי טיסה"),
        ("1", "על הצוות לבדוק את כמות הדלק לפני ההמראה."),
    ]


def test_hebrew_list_markers():
    assert [render("hebrew1", n) for n in (1, 2, 3)] == ["א", "ב", "ג"]


def test_a_document_without_a_numbered_outline_fails(docx_builder):
    # M0: the MCM types its numbers as text; not supported in the MVP
    doc = docx_builder()
    doc.paragraph("03.10 Typed number", style="Heading 1")

    with pytest.raises(JobFailed) as error:
        parse_docx(doc.bytes())

    assert error.value.error_code == "no_numbered_outline"


def test_a_file_that_is_not_a_docx_fails():
    with pytest.raises(JobFailed) as error:
        parse_docx(b"not a zip file")

    assert error.value.error_code == "unreadable_file"
