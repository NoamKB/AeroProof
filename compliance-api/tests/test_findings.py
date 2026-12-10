"""Quote verification and status derivation (decisions A5, A9, A10; review focus #2).
Pure functions: no database. All text invented."""

import pytest

from app.findings import ObligationIn, QuoteIn, derive_status, normalize, quote_in_chunk, verify

CHUNK = "The commander shall ensure that the final reserve fuel is not less than 30 minutes."


@pytest.mark.parametrize(
    "quote",
    [
        "final reserve fuel is not less than 30 minutes",
        "final  reserve\nfuel is not less\u00a0than 30 minutes",  # line break, no-break space
        "  the final reserve fuel ",  # surrounding spaces
    ],
)
def test_whitespace_does_not_matter(quote):
    assert quote_in_chunk(quote, CHUNK)


@pytest.mark.parametrize(
    "quote",
    [
        "final reserve fuel is not less than 45 minutes",  # a different value
        "Final reserve fuel",  # case is kept: quotes are verbatim
        "reserve fuel ... 30 minutes",  # an elision is not in the text
        "   ",  # nothing after normalization
    ],
)
def test_text_not_in_the_chunk_fails(quote):
    assert not quote_in_chunk(quote, CHUNK)


def test_hebrew_punctuation_and_nikud_are_equivalent():
    chunk = "על הטייס המפקד (טמ\u05f4ס) לוודא בדיקה טרום\u05beטיסה לפי נוהל 3.2"
    assert quote_in_chunk('טמ"ס', chunk)  # gershayim ״ written as "
    assert quote_in_chunk("טרום-טיסה", chunk)  # maqaf ־ written as -
    assert quote_in_chunk(
        "לוודא ב\u05b0\u05bcד\u05b4יק\u05b8ה", chunk
    )  # nikud in the quote, none in the chunk


def test_invisible_marks_from_pdf_extraction_are_ignored():
    chunk = "\u200fעל הטייס\u200f \u200e3.2\u200e לוודא"  # RLM / LRM around a number
    assert quote_in_chunk("על הטייס 3.2 לוודא", chunk)
    assert normalize("fu\u00adel") == "fuel"  # soft hyphen


def test_curly_quotes_and_dashes():
    chunk = 'Use the "NO-GO" list \u2013 see 8.3'
    assert quote_in_chunk("\u201cNO\u2011GO\u201d list - see 8.3", chunk)


def obligation(label, *quotes):
    return ObligationIn(
        text="duty", label=label, quotes=[QuoteIn(chunk_id=c, quote=q) for c, q in quotes]
    )


def test_verify_keeps_good_quotes_and_reports_dropped_ones():
    chunks = {1: CHUNK}
    obligations = [
        obligation("covered", (1, "not less than 30 minutes"), (1, "not less than 45 minutes")),
        obligation("covered", (99, "not less than 30 minutes")),  # cites an unknown chunk
    ]

    verified, dropped = verify(obligations, chunks)

    assert [q.quote for q in verified[0].quotes] == ["not less than 30 minutes"]
    assert verified[0].label == "covered"
    assert verified[1].label == "not_found"  # no evidence left (A10)
    assert [(d.obligation_idx, d.reason) for d in dropped] == [
        (0, "not_in_chunk"),
        (1, "chunk_not_found"),
    ]


def test_contradiction_without_a_verified_quote_becomes_not_found():
    verified, _ = verify([obligation("contradicted", (1, "45 minutes"))], {1: CHUNK})

    assert verified[0].label == "not_found"


def test_not_found_stays_not_found():
    verified, dropped = verify([obligation("not_found")], {})

    assert verified[0].label == "not_found" and dropped == []


@pytest.mark.parametrize(
    "labels, status",
    [
        (["covered", "covered"], "covered"),
        (["covered", "not_found"], "partial"),
        (["not_found", "not_found"], "no_evidence_found"),
        (["covered", "contradicted"], "possibly_non_compliant"),  # any contradicted wins
        (["contradicted", "not_found"], "possibly_non_compliant"),
        (["covered"], "covered"),
    ],
)
def test_derive_status(labels, status):
    assert derive_status(labels) == status
