"""Chunker: section-aware chunks with full paths and context (decisions A15, Q1). Table-driven."""

import pytest

from worker.ingest import Block
from worker.ingest.chunker import chunk_blocks


def heading(path: str, title: str) -> Block:
    return Block(tuple(path.split(".")), f"{path} {title}", kind="heading", title=title)


def para(path: str, text: str) -> Block:
    return Block(tuple(path.split(".")), text)


MANUAL = [
    heading("8", "Operating Procedures"),
    heading("8.3", "Flight Procedures"),
    para("8.3", "This section applies to all flights."),
    para("8.3.a", "a. Fuel policy."),
    para("8.3.a.i", "i. Planning minimums."),
    para("8.3.a", "- continuation bullet of item a"),
    para("8.3.b", "b. Altimeter settings."),
    heading("8.4", "All Weather Operations"),  # a heading with no text of its own
    para("8.4.a", "a. Low visibility."),
]


def test_one_chunk_per_level_2_item_with_section_intro_and_context():
    chunks = chunk_blocks(MANUAL)

    assert [(c.seq, c.section_path, c.paths, c.context) for c in chunks] == [
        (0, "8.3", ["8.3"], "8 Operating Procedures > 8.3 Flight Procedures"),
        (1, "8.3.a", ["8.3.a", "8.3.a.i"], "8 Operating Procedures > 8.3 Flight Procedures"),
        (2, "8.3.b", ["8.3.b"], "8 Operating Procedures > 8.3 Flight Procedures"),
        (3, "8.4.a", ["8.4.a"], "8 Operating Procedures > 8.4 All Weather Operations"),
    ]
    # Heading-only pieces (chapter 8, section 8.4) are dropped; their titles live in context
    assert chunks[0].text == "8.3 Flight Procedures\nThis section applies to all flights."
    assert chunks[1].text == (
        "a. Fuel policy.\ni. Planning minimums.\n- continuation bullet of item a"
    )


def test_an_item_above_the_limit_is_split_at_its_sub_items_and_packed():
    long = "x" * 40  # each sub-item is about 45 characters
    blocks = [para("1.1.a", "a. Item")] + [
        para(f"1.1.a.{roman}", f"{roman}. {long}") for roman in ("i", "ii", "iii", "iv")
    ]

    chunks = chunk_blocks(blocks, max_chars=95)

    # section_path: the most specific path holding the whole piece; paths: what is inside
    assert [(c.section_path, c.paths) for c in chunks] == [
        ("1.1.a", ["1.1.a", "1.1.a.i"]),
        ("1.1.a", ["1.1.a.ii", "1.1.a.iii"]),
        ("1.1.a.iv", ["1.1.a.iv"]),
    ]
    assert all(len(c.text) <= 95 for c in chunks)


def test_a_table_above_the_limit_is_split_by_rows_with_its_header_repeated():
    rows = "\n".join(f"Phase {n} | {n * 100} kg" for n in range(1, 7))
    table = Block(("1", "1", "a"), f"Phase | Minimum\n{rows}", kind="table")

    chunks = chunk_blocks([table], max_chars=60)

    assert len(chunks) > 1
    assert all(c.text.startswith("Phase | Minimum\n") for c in chunks)
    body_rows = [line for c in chunks for line in c.text.split("\n")[1:]]
    assert body_rows == rows.split("\n")  # every row once, in order


def test_a_long_paragraph_is_never_cut():
    paragraph = para("1.1.a", "a. " + "word " * 1000)

    [chunk] = chunk_blocks([paragraph], max_chars=4000)

    assert chunk.text == paragraph.text


@pytest.mark.parametrize(
    "blocks, expected_context",
    [
        (  # Hebrew titles and text (OM-C has Hebrew paragraphs)
            [heading("2", "נהלים"), heading("2.1", "דלק"), para("2.1.a", "א. כמות דלק מינימלית.")],
            "2 נהלים > 2.1 דלק",
        ),
        (  # an annex: its path is its title, shown once
            [
                Block(("Annex Forms",), "Annex Forms", kind="heading", title="Annex Forms"),
                Block(("Annex Forms",), "Form text."),
            ],
            "Annex Forms",
        ),
    ],
)
def test_context_in_hebrew_and_for_annexes(blocks, expected_context):
    [chunk] = chunk_blocks(blocks)

    assert chunk.context == expected_context
    assert chunk.text.endswith(blocks[-1].text)


def test_pdf_pages_become_chunks_with_their_page_number():
    blocks = [Block(("page 1",), "Line one", page=1), Block(("page 2",), "Line two", page=2)]

    chunks = chunk_blocks(blocks)

    assert [(c.section_path, c.page, c.text, c.context) for c in chunks] == [
        ("page 1", 1, "Line one", ""),
        ("page 2", 2, "Line two", ""),
    ]
