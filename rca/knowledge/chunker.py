"""Structure-aware chunking for specification documents.

Naive fixed-window chunking severs a requirement from the heading that gives it
meaning — a retrieved paragraph saying "this must complete within 30 seconds" is
useless without knowing which operation "this" is. So chunks are split on
Markdown headings first and only windowed inside a section when the section is
genuinely too long, and every chunk carries its heading trail.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$", re.MULTILINE)
_PARAGRAPH = re.compile(r"\n\s*\n")


@dataclass
class Chunk:
    text: str
    source_path: str
    #: e.g. "Deal Splitting › Settlement › Terminal states"
    heading_path: str = ""
    ordinal: int = 0
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return f"{self.source_path}#{self.ordinal}"

    @property
    def title(self) -> str:
        name = Path(self.source_path).name
        return f"{name} › {self.heading_path}" if self.heading_path else name

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "text": self.text,
            "source_path": self.source_path,
            "heading_path": self.heading_path,
            "ordinal": self.ordinal,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Chunk:
        return cls(
            text=data["text"],
            source_path=data["source_path"],
            heading_path=data.get("heading_path", ""),
            ordinal=int(data.get("ordinal", 0)),
            metadata=dict(data.get("metadata") or {}),
        )


def _sections(text: str) -> list[tuple[str, str]]:
    """Split Markdown into ``(heading_path, body)`` pairs."""
    matches = list(_HEADING.finditer(text))
    if not matches:
        return [("", text)]

    sections: list[tuple[str, str]] = []
    preamble = text[: matches[0].start()].strip()
    if preamble:
        sections.append(("", preamble))

    trail: list[str] = []
    for index, match in enumerate(matches):
        level = len(match.group(1))
        title = match.group(2).strip()
        trail = trail[: level - 1]
        while len(trail) < level - 1:
            trail.append("")
        trail.append(title)

        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end() : end].strip()
        if body:
            sections.append((" › ".join(t for t in trail if t), body))
    return sections


def _window(body: str, max_chars: int, overlap: int) -> list[str]:
    """Split an over-long section on paragraph boundaries with overlap."""
    if len(body) <= max_chars:
        return [body]

    parts = _PARAGRAPH.split(body)
    windows: list[str] = []
    current = ""
    for part in parts:
        if current and len(current) + len(part) + 2 > max_chars:
            windows.append(current.strip())
            tail = current[-overlap:] if overlap else ""
            current = f"{tail}\n\n{part}" if tail else part
        else:
            current = f"{current}\n\n{part}" if current else part
    if current.strip():
        windows.append(current.strip())

    # A single paragraph longer than the window still has to be cut somewhere.
    final: list[str] = []
    for window in windows:
        while len(window) > max_chars:
            final.append(window[:max_chars])
            window = window[max_chars - overlap :]
        if window:
            final.append(window)
    return final


def chunk_document(
    text: str,
    source_path: str,
    *,
    max_chars: int = 1200,
    overlap: int = 200,
    metadata: dict[str, str] | None = None,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading_path, body in _sections(text):
        for window in _window(body, max_chars, overlap):
            if not window.strip():
                continue
            # Prefixing the heading makes the chunk self-describing, which helps
            # both the keyword leg and the embedding.
            prefixed = f"{heading_path}\n\n{window}" if heading_path else window
            chunks.append(
                Chunk(
                    text=prefixed,
                    source_path=source_path,
                    heading_path=heading_path,
                    ordinal=len(chunks),
                    metadata=dict(metadata or {}),
                )
            )
    return chunks
