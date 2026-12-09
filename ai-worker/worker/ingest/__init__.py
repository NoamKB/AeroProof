"""Ingestion (M3): parse a manual into blocks, then split the blocks into chunks.

docx_parser / pdf_parser → list[Block] → chunker → list[Chunk] → PUT to compliance-api.
"""

from dataclasses import dataclass


@dataclass
class Block:
    """One paragraph, table or PDF line, in document order, with its place in the hierarchy.

    path: the manual's numbering, one label per level, e.g. ("8", "3", "b", "ii") for 8.3.b.ii.
    A bullet, an unnumbered paragraph or a table belongs to the path above it.
    text: as a reader sees it, Word's generated label included ("b. Fuel policy ...").
    title: set on chapter and section headings (levels 0 and 1): the heading without its number.
    """

    path: tuple[str, ...]
    text: str
    kind: str = "paragraph"  # paragraph | heading | table
    title: str | None = None
    page: int | None = None  # PDF only


def join_path(path: tuple[str, ...]) -> str:
    """("8", "3", "b", "ii") → "8.3.b.ii" (decisions A15)."""
    return ".".join(path)
