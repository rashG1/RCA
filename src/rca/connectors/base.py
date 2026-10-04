"""What every source connector provides. The sync engine (rca.sync) does the rest: diffing, indexing, removals."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


class SourceUnavailable(Exception):
    """The source couldn't be read completely. Never take this to mean that documents were deleted."""


@dataclass(frozen=True)
class SourceItem:
    """A document as a listing shows it: enough to tell whether it changed, without its content."""

    external_id: str
    title: str
    version: int
    path: tuple[str, ...]  # breadcrumb above the document, e.g. ("FreebyZone", "Product")
    updated_at: datetime | None = None


@dataclass(frozen=True)
class SourceDocument:
    external_id: str
    title: str
    version: int
    path: tuple[str, ...]
    updated_at: datetime | None
    url: str
    labels: tuple[str, ...]
    markdown: str


class Connector(Protocol):
    source_id: str
    source_type: str
    display_name: str

    async def list_items(self) -> list[SourceItem]:
        """Every document visible right now. Raises SourceUnavailable unless the listing is complete."""
        ...

    async def fetch(self, item: SourceItem) -> SourceDocument | None:
        """The document's current content, or None if it is no longer visible (deleted or restricted)."""
        ...

    async def current_versions(self, external_ids: list[str]) -> dict[str, int]:
        """Current versions of the given documents. Ids missing from the result are no longer visible."""
        ...

    async def aclose(self) -> None: ...
