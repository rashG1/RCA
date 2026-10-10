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
from rca.sources.excel.graph import Graph, GraphError
from rca.sources.excel.sheets import Layout, group_by_layout, row_to_markdown
from rca.sources.excel.workbooks import Workbook, WorkbookRef, local_workbooks, make_workbook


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
    account: str | None  # None until someone signs in to OneDrive
    workbook: WorkbookRef | None  # None until a workbook is picked
    layouts: list[Layout]
    onedrive_available: bool = False  # the Graph app credentials are configured
    local_dir: str | None = None  # the folder local workbooks are read from, if one is configured

    @property
    def state(self) -> str:
        if self.workbook is None:
            # A local workbook needs no sign-in, so only say "not connected" when OneDrive is the only way in.
            if self.account is None and self.local_dir is None:
                return "not connected"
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
        self._index_key: str | None = None  # the workbook version the map was built from

    async def aclose(self) -> None:
        await self.graph.aclose()

    # --- Dashboard actions ---

    async def status(self) -> ExcelStatus:
        account, workbook, layouts = await asyncio.gather(self.graph.account(), self.workbook(), self.layouts())
        return ExcelStatus(
            source_id=self.source_id,
            account=account,
            workbook=workbook,
            layouts=layouts,
            onedrive_available=self._config.client_id is not None,
            local_dir=str(self._config.local_dir) if self._config.local_dir else None,
        )

    def local_workbooks(self) -> list[WorkbookRef]:
        """The spreadsheets in the configured local folder, if there is one."""
        return local_workbooks(self._config)

    async def available_workbooks(self, query: str = "") -> tuple[list[WorkbookRef], str | None]:
        """Every workbook the user can pick, from both storages, and why OneDrive is missing if it is.

        A OneDrive failure (not signed in, token spent, Graph down) doesn't hide the local files: the dashboard
        lists what it can and shows the reason alongside.
        """
        refs = [ref for ref in self.local_workbooks() if query.lower() in ref.name.lower()]
        if self._config.client_id is None:
            return refs, None  # OneDrive isn't configured for this source at all
        try:
            online = await self.graph.search_workbooks(query)
        except GraphError as failure:
            return refs, str(failure)
        refs += [WorkbookRef("onedrive", item.item_id, item.name, item.web_url, item.last_modified) for item in online]
        return refs, None

    async def workbook(self) -> WorkbookRef | None:
        row = await self._pool.fetchrow(
            "SELECT storage, item_id, name, web_url, last_modified FROM excel_workbooks WHERE source_id = $1",
            self.source_id,
        )
        if row is None:
            return None
        return WorkbookRef(row["storage"], row["item_id"], row["name"], row["web_url"], row["last_modified"])

    async def pick_workbook(self, item_id: str, storage: str = "onedrive") -> list[Layout]:
        """Remember the chosen workbook, from OneDrive or the local folder, and discover its layouts."""
        ref = await self._resolve(item_id, storage)
        await self._pool.execute(
            "INSERT INTO excel_workbooks (source_id, storage, item_id, name, web_url, last_modified) "
            "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (source_id) DO UPDATE SET storage = EXCLUDED.storage, "
            "item_id = EXCLUDED.item_id, name = EXCLUDED.name, web_url = EXCLUDED.web_url, "
            "last_modified = EXCLUDED.last_modified, picked_at = now()",
            self.source_id,
            ref.storage,
            ref.item_id,
            ref.name,
            ref.url,
            ref.last_modified,
        )
        return await self.discover()

    async def _resolve(self, item_id: str, storage: str) -> WorkbookRef:
        if storage == "local":
            found = next((ref for ref in self.local_workbooks() if ref.item_id == item_id), None)
            if found is None:
                raise GraphError(f"{item_id!r} isn't a spreadsheet in this source's local folder.")
            return found
        item = await self.graph.item(item_id)
        return WorkbookRef("onedrive", item.item_id, item.name, item.web_url, item.last_modified)

    async def discover(self) -> list[Layout]:
        """Read every sheet's header row, group the sheets by layout, and keep any choices already made."""
        workbook = await self._open()
        headers = await workbook.read_header_rows(await workbook.sheet_names(), self._config.header_row)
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
        ref = await self._require_workbook()
        workbook = await self._open()
        layouts = {layout.signature: layout for layout in await self.layouts() if layout.configured}
        if not layouts:
            return []
        index = await self._id_index(workbook, layouts)
        wanted = [(test_id, *index[test_id]) for test_id in dict.fromkeys(test_ids) if test_id in index]
        if not wanted:
            return []
        widest = max(len(layouts[signature].headers) for _, _, _, signature in wanted)
        values_per_row = await workbook.read_rows([(sheet, row) for _, sheet, row, _ in wanted], widest)
        checked_at = datetime.now(tz=UTC)
        rows: list[SpecRow] = []
        for (test_id, sheet, row, signature), values in zip(wanted, values_per_row, strict=True):
            rows.append(
                SpecRow(
                    test_id=test_id,
                    sheet=sheet,
                    row=row,
                    markdown=row_to_markdown(layouts[signature], values),
                    url=ref.url,
                    checked_at=checked_at,
                )
            )
        return rows

    # --- Plumbing ---

    async def _require_workbook(self) -> WorkbookRef:
        ref = await self.workbook()
        if ref is None:
            raise GraphError(f"No workbook chosen for {self.source_id!r} yet. Pick one in the dashboard.")
        return ref

    async def _open(self) -> Workbook:
        """A reader for the chosen workbook, whichever storage it lives in."""
        return make_workbook(self._config, self.graph, await self._require_workbook())

    async def _id_index(self, workbook: Workbook, layouts: dict[str, Layout]) -> dict[str, tuple[str, int, str]]:
        """test id -> (sheet, row, layout). Cached until the workbook itself reports a change."""
        version = await workbook.version()
        if self._index_key == version:
            return self._index
        first = self._config.header_row + 1
        last = self._config.header_row + self._config.max_rows
        targets = [(layout, sheet) for layout in layouts.values() for sheet in layout.sheets]
        columns = await workbook.read_columns(
            [(sheet, layout.column_index(layout.id_column or layout.headers[0])) for layout, sheet in targets],
            first,
            last,
        )
        index: dict[str, tuple[str, int, str]] = {}
        for (layout, sheet), values in zip(targets, columns, strict=True):
            for offset, value in enumerate(values):
                test_id = value.strip()
                if test_id and test_id not in index:  # first sheet wins, so a duplicate id can't shadow another
                    index[test_id] = (sheet, first + offset, layout.signature)
        self._index, self._index_key = index, version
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
