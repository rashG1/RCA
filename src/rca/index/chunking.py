"""Split a markdown document into chunks for embedding and search.

A new section starts at every h1-h3 heading. Each chunk begins with a breadcrumb (path, page title, headings) so it
makes sense on its own, and stays under MAX_TOKENS. A block is only split when it alone is too long: tables then
repeat their header row, and code blocks keep their fences.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass

MAX_TOKENS = 500
SECTION_LEVELS = 3
_HEADING = re.compile(r"^(#{1,6}) (.+)$")


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    heading: str  # headings inside the page, e.g. "Rules"; the page title for text before the first heading
    text: str  # breadcrumb + body: exactly what is embedded and searched
    content_hash: str
    tokens: int


def estimate_tokens(text: str) -> int:
    """About 4 characters per token: close enough for budgeting English text."""
    return math.ceil(len(text) / 4)


def chunk_markdown(markdown: str, title: str, path: tuple[str, ...] = ()) -> list[Chunk]:
    chunks: list[Chunk] = []
    for headings, blocks in _sections(_split_blocks(markdown)):
        breadcrumb = " › ".join([*path, title, *headings])
        budget = max(MAX_TOKENS - estimate_tokens(breadcrumb) - 1, 100)
        for body in _pack(blocks, budget):
            text = f"{breadcrumb}\n\n{body}"
            chunks.append(
                Chunk(
                    ordinal=len(chunks),
                    heading=" › ".join(headings) or title,
                    text=text,
                    content_hash=hashlib.sha256(text.encode()).hexdigest(),
                    tokens=estimate_tokens(text),
                )
            )
    return chunks


def _split_blocks(markdown: str) -> list[str]:
    """Blocks separated by blank lines. Blank lines inside ``` fences don't split."""
    blocks: list[str] = []
    lines: list[str] = []
    in_fence = False
    for line in markdown.splitlines():
        if line.startswith("```"):
            in_fence = not in_fence
        if line.strip() or in_fence:
            lines.append(line)
        elif lines:
            blocks.append("\n".join(lines))
            lines = []
    if lines:
        blocks.append("\n".join(lines))
    return blocks


def _sections(blocks: list[str]) -> Iterator[tuple[list[str], list[str]]]:
    """(headings, body blocks) for each section. Headings are the open h1-h3 titles, outermost first."""
    open_headings: list[tuple[int, str]] = []
    body: list[str] = []
    for block in blocks:
        match = _HEADING.match(block)
        if match and "\n" not in block and len(match.group(1)) <= SECTION_LEVELS:
            if body:
                yield [title for _, title in open_headings], body
            body = []
            level = len(match.group(1))
            while open_headings and open_headings[-1][0] >= level:
                open_headings.pop()
            open_headings.append((level, match.group(2).strip()))
        else:
            body.append(block)
    if body:
        yield [title for _, title in open_headings], body


def _pack(blocks: list[str], budget: int) -> Iterator[str]:
    """Join consecutive blocks into bodies of at most `budget` tokens."""
    current: list[str] = []
    size = 0
    for block in blocks:
        for piece in _split_block(block, budget):
            tokens = estimate_tokens(piece) + 1
            if current and size + tokens > budget:
                yield "\n\n".join(current)
                current, size = [], 0
            current.append(piece)
            size += tokens
    if current:
        yield "\n\n".join(current)


def _split_block(block: str, budget: int) -> list[str]:
    if estimate_tokens(block) <= budget:
        return [block]
    lines = block.splitlines()
    if lines[0].startswith("```") and len(lines) > 2:
        inner = lines[1:-1] if lines[-1].startswith("```") else lines[1:]
        return [f"{lines[0]}\n{part}\n```" for part in _group(inner, budget - 4, "\n")]
    if lines[0].startswith("|") and len(lines) > 2:
        header = "\n".join(lines[:2])
        return [f"{header}\n{part}" for part in _group(lines[2:], budget - estimate_tokens(header) - 1, "\n")]
    if len(lines) > 1:
        return _group(lines, budget, "\n")
    return _group(block.split(" "), budget, " ")


def _group(parts: list[str], budget: int, separator: str) -> list[str]:
    """Join parts into strings of at most `budget` tokens. A part that alone is too long is cut."""
    budget = max(budget, 20)
    groups: list[str] = []
    current = ""
    for part in parts:
        while estimate_tokens(part) > budget:
            if current:
                groups.append(current)
                current = ""
            groups.append(part[: budget * 4])
            part = part[budget * 4 :]
        candidate = f"{current}{separator}{part}" if current else part
        if current and estimate_tokens(candidate) > budget:
            groups.append(current)
            current = part
        else:
            current = candidate
    if current:
        groups.append(current)
    return groups
