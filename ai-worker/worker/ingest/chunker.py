"""Blocks → chunks, following the manual's structure (decisions A15, A17).

- One chunk per level-2 item: all of 8.3.b, its sub-items included. Text between a section
  heading and its first item is a chunk of its own (path 8.3); so is chapter-level text.
- A chunk above MAX_CHARS is split at the next level down (8.3.b.i, 8.3.b.ii...), packing
  neighbours together up to the limit; then block by block. A table above the limit is split
  by rows, its first row repeated. A paragraph is never cut (only above HARD_MAX_CHARS, far
  beyond the embedding model's input limit, is it split at sentence ends).
- A chunk made only of headings is dropped: its titles are in the context of every chunk
  below it, and a heading alone would win searches for its own words without being evidence.

MAX_CHARS is a starting value to evaluate, not a proven optimum (owner, 2026-12-09).
"""

import re
from dataclasses import dataclass
from itertools import groupby

from worker.ingest import Block, join_path

MAX_CHARS = 4000  # about 1,000 tokens
HARD_MAX_CHARS = 20000  # about 5,000 tokens; the embedding model accepts 8,191
CHUNK_DEPTH = 3  # chapter, section, item: a chunk is one level-2 item


@dataclass
class Chunk:
    seq: int
    section_path: str  # the most specific path containing all of it, e.g. 8.3.b
    paths: list[str]  # every path inside it, for reference resolution
    context: str  # 8 Operating Procedures > 8.3 Flight Procedures (the manual is added by the API)
    page: int | None
    text: str


def size(blocks: list[Block]) -> int:
    return sum(len(block.text) + 1 for block in blocks)


def split_block(block: Block, max_chars: int) -> list[Block]:
    """Split one block that is too big on its own: a table by rows, header row repeated."""
    if block.kind == "table":
        header, *rows = block.text.split("\n")
        parts, lines = [], [header]
        for row in rows:
            if len(lines) > 1 and len("\n".join([*lines, row])) > max_chars:
                parts.append(lines)
                lines = [header]
            lines.append(row)
        parts.append(lines)
        return [Block(block.path, "\n".join(lines), "table", page=block.page) for lines in parts]
    if len(block.text) <= HARD_MAX_CHARS:
        return [block]
    sentences = re.split(r"(?<=[.!?])\s+", block.text)
    parts, current = [], ""
    for sentence in sentences:
        if current and len(current) + len(sentence) + 1 > HARD_MAX_CHARS:
            parts.append(current)
            current = ""
        current = f"{current} {sentence}".strip()
    parts.append(current)
    return [Block(block.path, part, block.kind, page=block.page) for part in parts]


def split(blocks: list[Block], depth: int, max_chars: int) -> list[list[Block]]:
    """Split blocks that share a path down to `depth` into pieces of at most max_chars."""
    if size(blocks) <= max_chars:
        return [blocks]
    if len(blocks) == 1:
        return [[part] for part in split_block(blocks[0], max_chars)]
    units = [list(unit) for _, unit in groupby(blocks, key=lambda b: b.path[: depth + 1])]
    if len(units) == 1:  # nothing deeper in the hierarchy: go block by block
        units = [[block] for block in blocks]

    pieces, current = [], []
    for unit in units:
        for part in split(unit, depth + 1, max_chars):  # a unit too big is split further
            if current and size(current) + size(part) > max_chars:
                pieces.append(current)
                current = []
            current = current + part
    pieces.append(current)
    return pieces


def common_path(blocks: list[Block]) -> tuple[str, ...]:
    first = blocks[0].path
    length = len(first)
    for block in blocks[1:]:
        length = min(length, len(block.path))
        while block.path[:length] != first[:length]:
            length -= 1
    return first[:length]


def context(path: tuple[str, ...], titles: dict[tuple[str, ...], str]) -> str:
    """Chapter and section titles above a path: "8 Operating Procedures > 8.3 Flight ..."."""
    parts = []
    for length in (1, 2):
        prefix = path[:length]
        if len(path) >= length and prefix in titles:
            title = titles[prefix]
            # An annex's path is its title: show it once
            parts.append(title if join_path(prefix) == title else f"{join_path(prefix)} {title}")
    return " > ".join(parts)


def chunk_blocks(blocks: list[Block], max_chars: int = MAX_CHARS) -> list[Chunk]:
    titles = {block.path: block.title for block in blocks if block.title}
    pieces = []
    for _, group in groupby(blocks, key=lambda b: b.path[:CHUNK_DEPTH]):
        pieces.extend(split(list(group), CHUNK_DEPTH, max_chars))

    chunks = []
    for piece in pieces:
        if all(block.kind == "heading" for block in piece):
            continue
        path = common_path(piece)
        chunks.append(
            Chunk(
                seq=len(chunks),
                section_path=join_path(path),
                paths=list(dict.fromkeys(join_path(block.path) for block in piece)),
                context=context(path, titles),
                page=piece[0].page,
                text="\n".join(block.text for block in piece),
            )
        )
    return chunks
