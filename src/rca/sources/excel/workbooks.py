"""Reading a workbook, whether it lives in OneDrive or in a local folder.

The source logic (layouts, column choices, id lookup) talks only to the `Workbook` protocol, so the two storage
kinds differ in nothing but how cells arrive: Graph reads ranges over HTTP in batches, and a local file is parsed
once with openpyxl and kept in memory until its timestamp changes.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol

from openpyxl import load_workbook

from rca.config import ExcelSourceConfig
from rca.sources.excel.graph import Graph, GraphError
from rca.sources.excel.sheets import column_letter

Storage = Literal["onedrive", "local"]
SPREADSHEETS = (".xlsx", ".xlsm")


@dataclass(frozen=True)
class WorkbookRef:
    """A workbook the user can pick: a OneDrive item, or a file in the configured local folder."""

    storage: Storage
    item_id: str  # the Graph item id, or the file name inside local_dir
    name: str
    url: str
    last_modified: datetime | None


class Workbook(Protocol):
    async def version(self) -> str:
        """Changes whenever the workbook changes, so a cached id -> row map can be invalidated."""
        ...

    async def sheet_names(self) -> list[str]: ...

    async def read_header_rows(self, sheets: list[str], row: int) -> dict[str, list[str]]: ...

    async def read_columns(self, targets: list[tuple[str, int]], first: int, last: int) -> list[list[str]]:
        """One list of cell values per (sheet, column index) target."""
        ...

    async def read_rows(self, targets: list[tuple[str, int]], width: int) -> list[list[str]]:
        """One row of `width` cells per (sheet, row number) target."""
        ...


class GraphWorkbook:
    """A workbook in OneDrive or SharePoint, read through Microsoft Graph in batched range requests."""

    def __init__(self, graph: Graph, api: object, item_id: str) -> None:
        self._graph = graph
        self._api = api
        self._item_id = item_id

    async def version(self) -> str:
        item = await self._graph.item(self._item_id)
        return str(item.last_modified)

    async def sheet_names(self) -> list[str]:
        listing = await self._graph.get(self._api.worksheets, item_id=self._item_id)  # type: ignore[attr-defined]
        return [sheet["name"] for sheet in listing["value"]]

    async def read_header_rows(self, sheets: list[str], row: int) -> dict[str, list[str]]:
        values = await self._ranges([(sheet, f"A{row}:ZZ{row}") for sheet in sheets])
        return {sheet: [str(cell) for cell in (cells or [[]])[0]] for sheet, cells in zip(sheets, values, strict=True)}

    async def read_columns(self, targets: list[tuple[str, int]], first: int, last: int) -> list[list[str]]:
        addresses = [(sheet, f"{column_letter(col)}{first}:{column_letter(col)}{last}") for sheet, col in targets]
        return [[str(row[0]) if row else "" for row in (cells or [])] for cells in await self._ranges(addresses)]

    async def read_rows(self, targets: list[tuple[str, int]], width: int) -> list[list[str]]:
        last = column_letter(width - 1)
        addresses = [(sheet, f"A{row}:{last}{row}") for sheet, row in targets]
        return [[str(cell) for cell in (cells or [[]])[0]] for cells in await self._ranges(addresses)]

    async def _ranges(self, addresses: list[tuple[str, str]]) -> list[list[list[str]]]:
        paths = [
            self._api.range.format(item_id=self._item_id, sheet=sheet, address=address)  # type: ignore[attr-defined]
            for sheet, address in addresses
        ]
        return [response.get("values") or [] for response in await self._graph.batch(paths)]


class LocalWorkbook:
    """A workbook in a local folder, parsed once with openpyxl and reloaded when its timestamp changes."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._cells: dict[str, list[list[str]]] = {}
        self._loaded_from: float | None = None

    async def version(self) -> str:
        return str(await asyncio.to_thread(lambda: self._path.stat().st_mtime))

    async def sheet_names(self) -> list[str]:
        return list(await self._sheets())

    async def read_header_rows(self, sheets: list[str], row: int) -> dict[str, list[str]]:
        cells = await self._sheets()
        return {sheet: list(_row(cells.get(sheet, []), row)) for sheet in sheets}

    async def read_columns(self, targets: list[tuple[str, int]], first: int, last: int) -> list[list[str]]:
        cells = await self._sheets()
        return [
            [_cell(_row(cells.get(sheet, []), number), col) for number in range(first, last + 1)]
            for sheet, col in targets
        ]

    async def read_rows(self, targets: list[tuple[str, int]], width: int) -> list[list[str]]:
        cells = await self._sheets()
        return [[_cell(_row(cells.get(sheet, []), number), col) for col in range(width)] for sheet, number in targets]

    async def _sheets(self) -> dict[str, list[list[str]]]:
        """Every cell as text, reloaded only when the file has been written since the last read."""
        stamp = await asyncio.to_thread(lambda: self._path.stat().st_mtime)
        if self._loaded_from != stamp:
            self._cells = await asyncio.to_thread(self._read_file)
            self._loaded_from = stamp
        return self._cells

    def _read_file(self) -> dict[str, list[list[str]]]:
        # data_only: a formula cell gives its last computed value, which is what a reader wants.
        book = load_workbook(self._path, read_only=True, data_only=True)
        try:
            return {
                name: [
                    ["" if cell is None else str(cell) for cell in row]
                    for row in book[name].iter_rows(values_only=True)
                ]
                for name in book.sheetnames
            }
        finally:
            book.close()


def make_workbook(config: ExcelSourceConfig, graph: Graph, ref: WorkbookRef) -> Workbook:
    if ref.storage == "local":
        return LocalWorkbook(local_path(config, ref.item_id))
    return GraphWorkbook(graph, config.api, ref.item_id)


def local_path(config: ExcelSourceConfig, name: str) -> Path:
    """Resolve a file name inside the configured folder, refusing anything that escapes it."""
    if config.local_dir is None:
        raise GraphError(f"No local_dir is configured for source {config.id!r}, so local files can't be read.")
    folder = config.local_dir.expanduser().resolve()
    path = (folder / name).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise GraphError(f"{name!r} isn't a file in {folder}.")
    return path


def local_workbooks(config: ExcelSourceConfig) -> list[WorkbookRef]:
    """The spreadsheets in the configured folder, newest first. Empty when no folder is configured."""
    if config.local_dir is None:
        return []
    folder = config.local_dir.expanduser().resolve()
    if not folder.is_dir():
        return []
    refs = [
        WorkbookRef(
            storage="local",
            item_id=path.name,
            name=path.name,
            url=path.as_uri(),
            last_modified=datetime.fromtimestamp(path.stat().st_mtime, tz=UTC),
        )
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in SPREADSHEETS and not path.name.startswith("~$")
    ]
    return sorted(refs, key=lambda ref: ref.last_modified or datetime.min.replace(tzinfo=UTC), reverse=True)


def _row(sheet: list[list[str]], number: int) -> list[str]:
    return sheet[number - 1] if 0 < number <= len(sheet) else []


def _cell(row: list[str], column: int) -> str:
    return row[column] if 0 <= column < len(row) else ""
