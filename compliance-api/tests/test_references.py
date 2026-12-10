"""Reference parsing (decisions A12, A20), table-driven. Forms from the M0 inspection, numbers
invented."""

import pytest

from app.retrieval.references import parse_reference, path_variants


@pytest.mark.parametrize(
    "ref, doc_type, path",
    [
        # same manual, nested items below a section
        ("paragraph 8.1.o", None, "8.1.o"),
        ("section 6.2.m", None, "6.2.m"),
        ("Section 5 of this Part", None, "5"),
        ("section 2.2 above", None, "2.2"),
        ("8.3.n", None, "8.3.n"),  # a bare dotted number, as the agent may pass it
        ("8.3.b.ii.(A).I", None, "8.3.b.ii.(A).I"),  # the deepest level (A15)
        # other manuals: "Part X" = OM-X, any case and spelling
        ("Part A 7.1", "OM-A", "7.1"),
        ("PART A, article 4.1.4.4", "OM-A", "4.1.4.4"),  # stale: resolves to not found
        ("OMA article 8.3.s", "OM-A", "8.3.s"),
        ("OM-B 2.1", "OM-B", "2.1"),
        ("Part D chapter 3.7", "OM-D", "3.7"),
        ("Part C 5.3 g", "OM-C", "5.3.g"),  # an item after a space
        ("Part D 3.1. c.", "OM-D", "3.1.c"),  # dots and spaces mixed
        ("Part B Section 7", "OM-B", "7"),
        ("MCM chapter 03.10", "MCM", "3.10"),  # zero-padded
    ],
)
def test_manual_references(ref, doc_type, path):
    reference = parse_reference(ref)

    assert (reference.doc_type, reference.path) == (doc_type, path)


@pytest.mark.parametrize(
    "ref",
    [
        "(0/+2/+4/+6)",  # an engine power setting, not a reference (M0 finding 16)
        "Part D chapters 1.1-1.10",  # a range
        "chapter 12 or 13 of operating regulations",  # a regulation, not a manual
        "section 96 of the Aviation Law",
        "table 7-1",
        "see above",  # no number at all
        "42",  # a lone number with no section word or manual
    ],
)
def test_not_a_manual_section(ref):
    reference = parse_reference(ref)

    assert reference.path is None
    assert reference.reason


def test_words_after_the_number_are_not_items():
    # Letters are items only below a section (N.N): "of", "to", "above" are words
    assert parse_reference("section 8.3 to be read with 8.4").path == "8.3"
    assert parse_reference("Part A chapter 5 of the manual").path == "5"


def test_path_variants_add_or_remove_parentheses_on_labels():
    # As written first, so every reference that resolved before resolves the same way
    assert path_variants("8.3.b.ix.B")[0] == "8.3.b.ix.B"
    assert "8.3.b.ix.(B)" in path_variants("8.3.b.ix.B")  # the A20 / A15 form
    assert "8.3.b.ii.A.I" in path_variants("8.3.b.ii.(A).I")  # and the other way round


def test_path_variants_never_change_section_numbers():
    assert path_variants("8.3") == ["8.3"]
    assert path_variants("4.1.4.4") == ["4.1.4.4"]  # decimal levels: no labels
    assert path_variants("8.3.n") == ["8.3.n", "8.3.(n)"]


def test_path_variants_are_bounded():
    # 2^n combinations: a deep path (from the LLM, up to 200 characters) must not explode
    assert len(path_variants("8.3.b.ii.A.I")) == 16  # 4 labels: the deepest real numbering
    deep = "8.3." + ".".join("abcdefghijklmnopqrstuvwxyz")
    assert path_variants(deep) == [deep]  # too many labels: only as written
