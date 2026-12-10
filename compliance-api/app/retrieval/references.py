"""Parse a typed cross-reference into (manual, section path) (decisions A12, A20).

The forms come from the M0 inspection of the real manuals:
- manual: "Part A" / "PART A" / "OMA" / "OM-A" all mean OM-A (the EU-OPS convention for Parts A-D);
  other manuals by name: MCM, SMS, ERP, MEL. No manual named → the manual the reference was
  read in (the resolver's `from`). "of this part", "above" → also that manual.
- number: "8.3.n", "8.1.o", "5.3 g", "3.1. c.", "8.3.b.ii.(A).I"; "chapter", "section",
  "article" and "paragraph" are used for the same level, so the word is ignored. "03.10" → "3.10".
  Letter items exist only below a section (N.N), so in "Section 5 of this Part" the "of" is
  not an item.
- not a manual reference: ranges ("chapters 1.1-1.10"), regulations and laws, tables, and text
  with neither a manual name, a section word nor a dotted number ("(0/+2/+4/+6)").
"""

import itertools
import re
from dataclasses import dataclass

MANUAL_PART = re.compile(r"\b(?:part|om)[\s-]?([a-d])\b", re.IGNORECASE)
MANUAL_NAME = re.compile(r"\b(mcm|sms|erp|mel)\b", re.IGNORECASE)
SECTION_WORD = re.compile(r"\b(?:chapters?|sections?|articles?|paragraphs?|para)\b", re.I)
NOT_A_MANUAL = re.compile(r"\b(?:regulations?|law|table)\b", re.IGNORECASE)
RANGE = re.compile(r"\d\s*[-–]\s*\d")

DECIMAL = re.compile(r"\d+")
LETTER = re.compile(r"([a-z])\1?", re.IGNORECASE)  # a..z, aa..zz (Word's letter labels)
ROMAN = re.compile(r"x{0,3}(?:ix|iv|v?i{0,3})", re.IGNORECASE)  # i..xxxix
PARENTHESES = re.compile(r"\([a-z0-9]{1,4}\)", re.IGNORECASE)  # (A), (1)
MAX_VARIANT_LABELS = 4  # the deepest numbering in the manuals: 8.3.b.ii.(A).I (at most 16 variants)


@dataclass
class Reference:
    doc_type: str | None  # normalized manual, e.g. "OM-A"; None: the manual it was read in
    path: str | None  # e.g. "8.3.n"; None when not a manual reference
    reason: str | None = None  # why path is None


def is_label(token: str) -> bool:
    return any(p.fullmatch(token) for p in (LETTER, ROMAN, PARENTHESES)) and token != ""


def parse_number(text: str) -> str | None:
    """The section path at the first digit: "8.3 n of ..." → "8.3.n"; "5 of this" → "5"."""
    start = re.search(r"\d", text)
    if start is None:
        return None
    tokens = [t for t in re.split(r"[\s.,;:]+", text[start.start() :]) if t]
    parts: list[str] = []
    for token in tokens:
        if DECIMAL.fullmatch(token) and all(DECIMAL.fullmatch(p) for p in parts):
            parts.append(str(int(token)))  # "03" → "3" (MCM zero-pads)
        elif len(parts) >= 2 and is_label(token):
            parts.append(token)  # an item below a section: 8.3.n, 8.3.b.ii.(A)
        else:
            break
    return ".".join(parts) or None


def parse_reference(ref: str) -> Reference:
    if RANGE.search(ref):
        return Reference(None, None, "ranges are not resolved")
    if NOT_A_MANUAL.search(ref):
        return Reference(None, None, "not a reference to a manual section")

    doc_type = None
    rest = ref
    if match := MANUAL_PART.search(ref):
        doc_type = f"OM-{match.group(1).upper()}"
        rest = ref[: match.start()] + " " + ref[match.end() :]
    elif match := MANUAL_NAME.search(ref):
        doc_type = match.group(1).upper()
        rest = ref[: match.start()] + " " + ref[match.end() :]

    path = parse_number(rest)
    looks_like_a_reference = doc_type or SECTION_WORD.search(ref) or (path and "." in path)
    if not looks_like_a_reference:
        return Reference(None, None, "not a reference to a manual section")
    if path is None:
        return Reference(doc_type, None, "no section number")
    return Reference(doc_type, path)


def path_variants(path: str) -> list[str]:
    """The path as written first, then with parentheses added to or removed from each label below
    a section: a reference may write "8.3.b.ix.B" for the item numbered "8.3.b.ix.(B)" (A20
    limitation found in the M3 A15 check). Section numbers (8.3) never change.

    2^n variants for n label levels: a path with more than MAX_VARIANT_LABELS labels (the
    reference comes from the LLM, up to 200 characters) is tried only as written."""
    options = []
    for i, part in enumerate(path.split(".")):
        if i < 2 or DECIMAL.fullmatch(part):
            options.append([part])
        elif PARENTHESES.fullmatch(part):
            options.append([part, part[1:-1]])  # (B) → B
        else:
            options.append([part, f"({part})"])  # B → (B)
    if sum(len(o) > 1 for o in options) > MAX_VARIANT_LABELS:
        return [path]
    return [".".join(parts) for parts in itertools.product(*options)]
