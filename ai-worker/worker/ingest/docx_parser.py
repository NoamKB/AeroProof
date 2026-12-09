"""DOCX → blocks, with Word's automatic numbering rebuilt (decisions A15; M0 notes D-M0-1).

Word does not store generated numbers in the text: a heading reads "Flight Procedures", not
"8.3 Flight Procedures". The numbers come from word/numbering.xml plus each paragraph's list
(numId) and level (ilvl). We count them the way Word does:
- a level's counter goes up on each of its paragraphs and restarts when a higher level goes up;
- lists that share one abstract definition share counters (heading outlines often do), unless a
  list restarts a level (startOverride);
- a level without a start value starts at 0 (OM-A's chapters are 0..9; OM-D's start at 1).

Only the main outline, the list used by Heading 1 paragraphs, defines section paths. Paragraphs
of other lists keep their label in the text but belong to the current path. Everything before
the first chapter (approval pages, table of contents) is front matter and is skipped (A15).
Tables are read in document order, each row once (a merged cell is one w:tc element).

Ported from the M0 inspection scripts (inspect_numbering.py, inspect_hierarchy.py).
"""

import io
from collections import Counter, defaultdict
from dataclasses import dataclass

import docx
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from worker.errors import JobFailed
from worker.ingest import Block

ROMAN = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
         (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]  # fmt: skip
HEBREW_LETTERS = "אבגדהוזחטיכלמנסעפצקרשת"


@dataclass
class Level:
    fmt: str  # numFmt: decimal, lowerLetter, lowerRoman, upperLetter, upperRoman, bullet...
    text: str  # lvlText, e.g. "%1." (chapter), "%1.%2" (section), "%3." (item), "(%5)"
    start: int


@dataclass
class Numbering:
    levels: dict[str, dict[int, Level]]  # abstract definition id → its levels
    abstract_of: dict[int, str]  # list id (numId) → abstract definition id
    start_overrides: dict[int, dict[int, int]]  # numId → {ilvl: start} (the list restarts)


# --- Rendering numbers --------------------------------------------------------------------


def to_roman(n: int) -> str:
    out = ""
    for value, letters in ROMAN:
        while n >= value:
            out, n = out + letters, n - value
    return out or str(n)


def to_letter(n: int) -> str:  # Word: a..z, then aa..zz
    if n < 1:
        return str(n)
    return chr(ord("a") + (n - 1) % 26) * ((n - 1) // 26 + 1)


def render(fmt: str, n: int) -> str | None:
    """A counter value in a level's format; None for levels without a label (bullets)."""
    if fmt in ("bullet", "none"):
        return None
    if fmt in ("lowerLetter", "upperLetter"):
        letter = to_letter(n)
        return letter.upper() if fmt == "upperLetter" else letter
    if fmt in ("lowerRoman", "upperRoman"):
        roman = to_roman(n)
        return roman.upper() if fmt == "upperRoman" else roman
    if fmt in ("hebrew1", "hebrew2") and 1 <= n <= len(HEBREW_LETTERS):
        return HEBREW_LETTERS[n - 1]  # א, ב, ג... (Hebrew list markers, review focus #1)
    if fmt == "decimalZero":
        return f"{n:02d}"
    return str(n)  # decimal, and any format we do not know


# --- Reading the numbering definitions ----------------------------------------------------


def load_numbering(document) -> Numbering:
    root = document.part.numbering_part.element  # python-docx creates an empty one if missing
    levels: dict[str, dict[int, Level]] = {}
    style_links: dict[str, str] = {}  # abstract id → style id, for lists defined by a list style
    for abstract in root.findall(qn("w:abstractNum")):
        abstract_id = abstract.get(qn("w:abstractNumId"))
        own = {}
        for lvl in abstract.findall(qn("w:lvl")):

            def val(tag: str, default: str, lvl=lvl) -> str:
                element = lvl.find(qn(tag))
                return element.get(qn("w:val"), default) if element is not None else default

            # OOXML: a level without w:start starts at 0
            own[int(lvl.get(qn("w:ilvl")))] = Level(
                val("w:numFmt", "decimal"), val("w:lvlText", ""), int(val("w:start", "0"))
            )
        levels[abstract_id] = own
        link = abstract.find(qn("w:numStyleLink"))
        if link is not None:
            style_links[abstract_id] = link.get(qn("w:val"))

    abstract_of: dict[int, str] = {}
    start_overrides: dict[int, dict[int, int]] = {}
    for num in root.findall(qn("w:num")):
        num_id = int(num.get(qn("w:numId")))
        abstract_of[num_id] = num.find(qn("w:abstractNumId")).get(qn("w:val"))
        for override in num.findall(qn("w:lvlOverride")):
            start = override.find(qn("w:startOverride"))
            if start is not None:
                ilvl = int(override.get(qn("w:ilvl")))
                start_overrides.setdefault(num_id, {})[ilvl] = int(start.get(qn("w:val")))

    # A list defined through a list style (numStyleLink) has no levels of its own: the style
    # points to another list, whose abstract definition holds them. Use that definition, so
    # both share levels and counters.
    for abstract_id, style_id in style_links.items():
        target = linked_abstract(document, style_id, abstract_of)
        if target is not None:
            for num_id, linked in abstract_of.items():
                if linked == abstract_id:
                    abstract_of[num_id] = target
    return Numbering(levels, abstract_of, start_overrides)


def linked_abstract(document, style_id: str, abstract_of: dict[int, str]) -> str | None:
    for style in document.styles.element.findall(qn("w:style")):
        if style.get(qn("w:styleId")) != style_id:
            continue
        num_id = style.find(f"{qn('w:pPr')}/{qn('w:numPr')}/{qn('w:numId')}")
        if num_id is not None:
            return abstract_of.get(int(num_id.get(qn("w:val"))))
    return None


def paragraph_numbering(paragraph: Paragraph) -> tuple[int, int] | None:
    """(numId, ilvl) from the paragraph or its style chain, or None if not numbered."""
    sources = [paragraph._p.pPr]
    style = paragraph.style
    while style is not None:
        sources.append(style.element.pPr)
        style = style.base_style
    num_id = ilvl = None
    for ppr in sources:
        if ppr is None or ppr.numPr is None:
            continue
        if num_id is None and ppr.numPr.numId is not None:
            num_id = ppr.numPr.numId.val
        if ilvl is None and ppr.numPr.ilvl is not None:
            ilvl = ppr.numPr.ilvl.val
    if num_id is None or num_id == 0:  # numId 0 means "numbering switched off"
        return None
    return num_id, ilvl or 0


def is_heading_1(paragraph: Paragraph) -> bool:
    style = paragraph.style
    while style is not None:
        if style.name == "Heading 1":
            return True
        style = style.base_style
    return False


# --- Counting like Word --------------------------------------------------------------------


class Counters:
    """Word's list counters, shared by all lists of one abstract definition."""

    def __init__(self, numbering: Numbering):
        self.numbering = numbering
        self.count: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        self.start: dict[str, dict[int, int]] = defaultdict(dict)  # restarted levels
        self.seen: set[int] = set()

    def level(self, abstract: str, ilvl: int) -> Level:
        return self.numbering.levels.get(abstract, {}).get(ilvl, Level("decimal", "", 0))

    def step(self, num_id: int, ilvl: int) -> str:
        """Count one paragraph of list num_id at level ilvl; returns the abstract id."""
        abstract = self.numbering.abstract_of[num_id]
        count = self.count[abstract]
        if num_id not in self.seen:  # first paragraph of this list: apply its restarts
            self.seen.add(num_id)
            for lvl, start in self.numbering.start_overrides.get(num_id, {}).items():
                count[lvl] = 0
                self.start[abstract][lvl] = start
        count[ilvl] += 1
        for deeper in [lvl for lvl in count if lvl > ilvl]:
            count[deeper] = 0
        return abstract

    def value(self, abstract: str, ilvl: int) -> int:
        start = self.start[abstract].get(ilvl, self.level(abstract, ilvl).start)
        return self.count[abstract][ilvl] + start - 1

    def label(self, abstract: str, ilvl: int) -> str | None:
        """The label Word displays, e.g. "8.3" for a section, "b." for an item."""
        level = self.level(abstract, ilvl)
        if render(level.fmt, 0) is None:
            return None  # bullet
        text = level.text
        for lvl in range(ilvl, -1, -1):  # %10 does not exist (9 levels), so order is safe
            placeholder = f"%{lvl + 1}"
            if placeholder in text:
                rendered = render(self.level(abstract, lvl).fmt, self.value(abstract, lvl))
                text = text.replace(placeholder, rendered or "")
        return text.strip() or None

    def segment(self, abstract: str, ilvl: int) -> str | None:
        """This level's own part of the path: "8", "3", "b", "ii", "(A)"."""
        level = self.level(abstract, ilvl)
        own = render(level.fmt, self.value(abstract, ilvl))
        if own is None:
            return None
        others = [f"%{lvl + 1}" for lvl in range(ilvl)]
        if any(p in level.text for p in others) or f"%{ilvl + 1}" not in level.text:
            return own  # "%1.%2" → just "3": the parents are in the path already
        return level.text.replace(f"%{ilvl + 1}", own).strip().rstrip(".").strip()  # "(A)"

    def path(self, abstract: str, ilvl: int) -> tuple[str, ...]:
        """Path down to ilvl. A level never counted (an "i." directly under a section, with no
        "a." above it) is left out, as Word shows it: no empty segment."""
        parts = []
        for lvl in range(ilvl + 1):
            if self.count[abstract][lvl] > 0:
                part = self.segment(abstract, lvl)
                if part:
                    parts.append(part)
        return tuple(parts)


# --- Walking the document --------------------------------------------------------------------


def clean(text: str) -> str:
    return " ".join(text.split())  # tabs, line breaks, repeated and non-breaking spaces


def body_elements(container):
    """Paragraphs and tables in document order, also inside content controls (w:sdt)."""
    for child in container.iterchildren():
        if child.tag in (qn("w:p"), qn("w:tbl")):
            yield child
        elif child.tag == qn("w:sdt"):
            content = child.find(qn("w:sdtContent"))
            if content is not None:
                yield from body_elements(content)


def table_rows(table) -> list[str]:
    """One line per row, cells joined by " | " (decisions A17)."""
    rows = []
    for tr in table.iterchildren(qn("w:tr")):
        # One w:tc per real cell: a horizontally merged cell appears once; the continuation
        # cells of a vertical merge are empty and are skipped (M0 finding 22)
        cells = [text for tc in tr.iterchildren(qn("w:tc")) if (text := cell_text(tc))]
        if cells:
            rows.append(" | ".join(cells))
    return rows


def cell_text(cell) -> str:
    parts = []
    for child in body_elements(cell):
        if child.tag == qn("w:p"):
            parts.append(Paragraph(child, None).text)
        else:
            parts.extend(table_rows(child))  # a nested table, flattened into the cell
    return clean(" ".join(parts))


def main_outline(paragraphs: list[Paragraph], numbering: Numbering) -> str | None:
    """The abstract definition used by most numbered Heading 1 paragraphs."""
    lists = Counter()
    for paragraph in paragraphs:
        info = paragraph_numbering(paragraph)
        if info and info[0] in numbering.abstract_of and is_heading_1(paragraph):
            lists[numbering.abstract_of[info[0]]] += 1
    return lists.most_common(1)[0][0] if lists else None


def parse_docx(content: bytes) -> list[Block]:
    try:
        document = docx.Document(io.BytesIO(content))
    except Exception:
        raise JobFailed("the file is not a readable DOCX", "unreadable_file") from None

    numbering = load_numbering(document)
    body = document._body  # the parent python-docx needs to read a paragraph's style
    elements = [
        Paragraph(el, body) if el.tag == qn("w:p") else el
        for el in body_elements(document.element.body)
    ]
    paragraphs = [el for el in elements if isinstance(el, Paragraph)]
    main = main_outline(paragraphs, numbering)
    if main is None:
        # e.g. section numbers typed as text (M0: MCM): not supported in the MVP (decisions D7)
        raise JobFailed("no numbered Heading 1 outline found", "no_numbered_outline")

    counters = Counters(numbering)
    blocks: list[Block] = []
    path: tuple[str, ...] = ()
    started = False  # False while in the front matter, before the first chapter

    for element in elements:
        if not isinstance(element, Paragraph):  # a table: belongs to the current path
            rows = table_rows(element)
            if started and rows:
                blocks.append(Block(path, "\n".join(rows), kind="table"))
            continue

        text = clean(element.text)
        has_text = bool(text)  # before a label is added: an empty numbered item is no block
        info = paragraph_numbering(element)
        abstract = numbering.abstract_of.get(info[0]) if info else None
        # Word counts a numbered paragraph even when it is empty, so count before skipping
        if abstract is not None:
            counters.step(info[0], info[1])

        if abstract == main:
            ilvl = info[1]
            label = counters.label(main, ilvl)
            if label is None:  # a bullet level of the outline: belongs to the current path
                kind, title, text = "paragraph", None, f"- {text}"
            else:
                started = started or ilvl == 0
                path = counters.path(main, ilvl)
                heading = ilvl <= 1  # chapter or section
                kind, title = ("heading", text) if heading else ("paragraph", None)
                text = f"{label} {text}"
        elif started and has_text and is_heading_1(element):
            # A Heading 1 outside the outline, e.g. an annex in its own list numbered 1., 2.
            # (its number would collide with chapters 1 and 2): its title becomes the path
            path, kind, title = (text,), "heading", text
        else:
            label = counters.label(abstract, info[1]) if abstract is not None else None
            kind, title = "paragraph", None
            if abstract is not None:
                text = f"{label} {text}" if label else f"- {text}"

        if started and has_text:
            blocks.append(Block(path, text, kind=kind, title=title))

    if not blocks:
        raise JobFailed("no text after the front matter", "no_extractable_text")
    return blocks
