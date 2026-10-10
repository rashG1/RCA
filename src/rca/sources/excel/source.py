"""The Excel live source: discover sheet layouts, remember the column choices, and look up rows by test id.

Nothing is indexed. An investigation asks for the rows of the tests that failed, and only those rows are read:
one small request builds an id -> row map (cached until the workbook changes), then one batched request per 20
rows fetches them.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime

import asyncpg
import httpx

from rca.config import ExcelSourceConfig
from rca.sources.excel.graph import DriveItem, Graph, GraphError
from rca.sources.excel.sheets import Layout, group_by_layout, row_to_markdown


@dataclass(frozen=True)
class SpecRow:
    """One matched spreadsheet row, ready to be used as evidence."""

    test_id: str
    sheet: str
    row: int
    markdown: str
    url: str
    checked_at: datetime


@dataclass(frozen=True)
class ExcelStatus:
    source_id: str
    account: str | None  # None until someone signs in
    workbook: DriveItem | None  # None until a workbook is picked
    layouts: list[Layout]

    @property
    def state(self) -> str:
        if self.account is None:
            return "not connected"
        if self.workbook is None:
            return "no workbook"
        if not any(layout.configured for layout in self.layouts):
            return "needs columns"
        return "ready"


class ExcelSource:
    def __init__(
        self,
        config: ExcelSourceConfig,
        pool: asyncpg.Pool,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.source_id = config.id
        self.display_name = f"Excel · {config.id}"
        self._config = config
        self._pool = pool
        self.graph = Graph(config, pool, transport=transport)
        self._index: dict[str, tuple[str, int, str]] = {}  # test id -> (sheet, row, layout signature)
        self._index_key: tuple[str, datetime | None] | None = None  # the workbook version the map was built from

    async def aclose(self) -> None:
        await self.graph.aclose()

    # --- Dashboard actions ---

    async def status(self) -> ExcelStatus:
        account, workbook, layouts = await asyncio.gather(self.graph.account(), self.workbook(), self.layouts())
        return ExcelStatus(self.source_id, account, workbook, layouts)

    async def workbook(self) -> DriveItem | None:
        row = await self._pool.fetchrow(
            "SELECT item_id, name, web_url, last_modified FROM excel_workbooks WHERE source_id = $1", self.source_id
        )
        if row is None:
            return None
        return DriveItem(row["item_id"], row["name"], row["web_url"], row["last_modified"])

    async def pick_workbook(self, item_id: str) -> list[Layout]:
        """Remember the chosen workbook and discover its layouts in one step."""
        item = await self.graph.item(item_id)
        await self._pool.execute(
            "INSERT INTO excel_workbooks (source_id, item_id, name, web_url, last_modified) "
            "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (source_id) DO UPDATE SET item_id = EXCLUDED.item_id, "
            "name = EXCLUDED.name, web_url = EXCLUDED.web_url, last_modified = EXCLUDED.last_modified, "
            "picked_at = now()",
            self.source_id,
            item.item_id,
            item.name,
            item.web_url,
            item.last_modified,
        )
        return await self.discover()

    async def discover(self) -> list[Layout]:
        """Read every sheet's header row, group the sheets by layout, and keep any choices already made."""
        item = await self._require_workbook()
        listing = await self.graph.get(self._api.worksheets, item_id=item.item_id)
        sheets = [sheet["name"] for sheet in listing["value"]]
        header_row = self._config.header_row
        addresses = [
            self._api.range.format(item_id=item.item_id, sheet=sheet, address=f"A{header_row}:ZZ{header_row}")
            for sheet in sheets
        ]
        responses = await self.graph.batch(addresses)
        headers = {
            sheet: [str(cell) for cell in (response.get("values") or [[]])[0]]
            for sheet, response in zip(sheets, responses, strict=True)
        }
        layouts = group_by_layout(headers)
        await self._save_discovered(layouts)
        self._index_key = None  # sheets or columns may have moved
        return await self.layouts()

    async def layouts(self) -> list[Layout]:
        rows = await self._pool.fetch(
            "SELECT signature, sheets, headers, selected, id_column FROM excel_layouts "
            "WHERE source_id = $1 ORDER BY array_length(sheets, 1) DESC, signature",
            self.source_id,
        )
        return [
            Layout(
                signature=row["signature"],
                headers=list(row["headers"]),
                sheets=list(row["sheets"]),
                selected=list(row["selected"]),
                id_column=row["id_column"],
            )
            for row in rows
        ]

    async def save_columns(self, signature: str, selected: list[str], id_column: str | None) -> Layout:
        """Store which columns this layout shows the bot, and which one holds the test id."""
        layouts = {layout.signature: layout for layout in await self.layouts()}
        layout = layouts.get(signature)
        if layout is None:
            raise LookupError(f"No layout {signature!r} for source {self.source_id!r}")
        unknown = set(selected) - set(layout.headers)
        if unknown:
            raise ValueError(f"These columns aren't in the sheet: {sorted(unknown)}")
        if id_column is not None and id_column not in selected:
            raise ValueError(f"The id column {id_column!r} must be one of the selected columns")
        await self._pool.execute(
            "UPDATE excel_layouts SET selected = $3, id_column = $4, updated_at = now() "
            "WHERE source_id = $1 AND signature = $2",
            self.source_id,
            signature,
            selected,
            id_column,
        )
        self._index_key = None  # the id column may have changed
        layout.selected, layout.id_column = selected, id_column
        return layout

    # --- What an investigation calls ---

    async def lookup(self, test_ids: list[str]) -> list[SpecRow]:
        """The spec rows for these test ids. Reads only the matching rows, batched."""
        item = await self._require_workbook()
        layouts = {layout.signature: layout for layout in await self.layouts() if layout.configured}
        if not layouts:
            return []
        index = await self._id_index(item, layouts)
        wanted = [(test_id, *index[test_id]) for test_id in dict.fromkeys(test_ids) if test_id in index]
        if not wanted:
            return []
        addresses = [
            self._api.range.format(item_id=item.item_id, sheet=sheet, address=layouts[signature].row_range(row))
            for _, sheet, row, signature in wanted
        ]
        responses = await self.graph.batch(addresses)
        checked_at = datetime.now(tz=UTC)
        rows: list[SpecRow] = []
        for (test_id, sheet, row, signature), response in zip(wanted, responses, strict=True):
            values = [str(cell) for cell in (response.get("values") or [[]])[0]]
            rows.append(
                SpecRow(
                    test_id=test_id,
                    sheet=sheet,
                    row=row,
                    markdown=row_to_markdown(layouts[signature], values),
                    url=item.web_url,
                    checked_at=checked_at,
                )
            )
        return rows

    # --- Plumbing ---

    @property
    def _api(self):  # noqa: ANN202 - the GraphApi model from rca.yaml
        return self._config.api

    async def _require_workbook(self) -> DriveItem:
        workbook = await self.workbook()
        if workbook is None:
            raise GraphError(f"No workbook chosen for {self.source_id!r} yet. Pick one in the dashboard.")
        return workbook

    async def _id_index(self, item: DriveItem, layouts: dict[str, Layout]) -> dict[str, tuple[str, int, str]]:
        """test id -> (sheet, row, layout). Cached until Microsoft reports the workbook changed."""
        current = await self.graph.item(item.item_id)
        key = (current.item_id, current.last_modified)
        if self._index_key == key:
            return self._index
        first = self._config.header_row + 1
        last = self._config.header_row + self._config.max_rows
        targets = [(layout, sheet) for layout in layouts.values() for sheet in layout.sheets]
        addresses = [
            self._api.range.format(item_id=item.item_id, sheet=sheet, address=layout.id_column_range(first, last))
            for layout, sheet in targets
        ]
        responses = await self.graph.batch(addresses)
        index: dict[str, tuple[str, int, str]] = {}
        for (layout, sheet), response in zip(targets, responses, strict=True):
            for offset, cells in enumerate(response.get("values") or []):
                test_id = str(cells[0] if cells else "").strip()
                if test_id and test_id not in index:  # first sheet wins, so a duplicate id can't shadow another
                    index[test_id] = (sheet, first + offset, layout.signature)
        self._index, self._index_key = index, key
        await self._pool.execute(
            "UPDATE excel_workbooks SET last_modified = $2 WHERE source_id = $1", self.source_id, current.last_modified
        )
        return index

    async def _save_discovered(self, layouts: list[Layout]) -> None:
        """Upsert what discovery found, keeping existing column choices for layouts that still exist."""
        async with self._pool.acquire() as conn, conn.transaction():
            signatures = [layout.signature for layout in layouts]
            await conn.execute(
                "DELETE FROM excel_layouts WHERE source_id = $1 AND signature <> ALL($2::text[])",
                self.source_id,
                signatures,
            )
            await conn.executemany(
                "INSERT INTO excel_layouts (source_id, signature, sheets, headers) VALUES ($1, $2, $3, $4) "
                "ON CONFLICT (source_id, signature) DO UPDATE SET sheets = EXCLUDED.sheets, "
                "headers = EXCLUDED.headers, updated_at = now()",
                [(self.source_id, layout.signature, layout.sheets, layout.headers) for layout in layouts],
            )
