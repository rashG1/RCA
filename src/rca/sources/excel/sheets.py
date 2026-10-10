"""Sheet layouts: group sheets that share a header row, and turn one row into text the bot can read."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


@dataclass
class Layout:
    """One distinct column layout, and every sheet that uses it."""

    signature: str
    headers: list[str]
    sheets: list[str] = field(default_factory=list)
    selected: list[str] = field(default_factory=list)  # columns to show the bot; empty = not configured yet
    id_column: str | None = None  # which column holds the test id; without it the layout is skipped

    @property
    def configured(self) -> bool:
        return bool(self.id_column and self.selected)

    def column_index(self, name: str) -> int:
        return self.headers.index(name)

    def row_range(self, row: int) -> str:
        """The A1 address covering this layout's columns on one row, e.g. "A7:F7"."""
        return f"A{row}:{column_letter(len(self.headers) - 1)}{row}"

    def id_column_range(self, first_row: int, last_row: int) -> str:
        """The A1 address of just the id column, e.g. "B2:B5000" — the one read that finds every row."""
        letter = column_letter(self.column_index(self.id_column or self.headers[0]))
        return f"{letter}{first_row}:{letter}{last_row}"


def signature_of(headers: list[str]) -> str:
    """A stable id for a header row, so sheets with the same columns are configured together."""
    normalized = [header.strip().casefold() for header in headers]
    return hashlib.sha256("\u0000".join(normalized).encode()).hexdigest()[:16]


def group_by_layout(sheet_headers: dict[str, list[str]]) -> list[Layout]:
    """Group sheets by their header row. Sheets with no headers at all are left out."""
    layouts: dict[str, Layout] = {}
    for sheet, headers in sheet_headers.items():
        clean = [header.strip() for header in headers if header.strip()]
        if not clean:
            continue
        signature = signature_of(clean)
        layout = layouts.setdefault(signature, Layout(signature=signature, headers=clean))
        layout.sheets.append(sheet)
    return list(layouts.values())


def column_letter(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    letters = ""
    index += 1
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def row_to_markdown(layout: Layout, values: list[str]) -> str:
    """One spreadsheet row as a markdown block: the id as a heading, then the selected columns."""
    cells = dict(zip(layout.headers, values, strict=False))
    lines = [f"## {cells.get(layout.id_column or '', '').strip() or 'Test case'}"]
    for column in layout.selected:
        value = str(cells.get(column, "")).strip()
        if value and column != layout.id_column:
            lines.append(f"**{column}:** {value}")
    return "\n\n".join(lines)
