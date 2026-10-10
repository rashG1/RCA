"""The JSON the dashboard API returns. frontend/src/api/types.ts mirrors these models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from rca.failures import FailureEvidence
from rca.index.search import SearchHit
from rca.sources.excel import ExcelStatus, SpecRow
from rca.sources.excel.sheets import Layout
from rca.sources.excel.workbooks import WorkbookRef
from rca.status import SourceStatus


class Change(BaseModel):
    action: Literal["created", "restored", "updated", "removed"]
    external_id: str
    title: str
    from_version: int | None
    to_version: int | None


class SyncRun(BaseModel):
    id: int
    trigger: str  # cli, dashboard, search
    status: str  # running, succeeded, failed, blocked
    started_at: datetime
    finished_at: datetime | None
    pages_seen: int
    created: int
    updated: int
    unchanged: int
    removed: int
    chunks_embedded: int
    chunks_reused: int
    changes: list[Change]
    message: str | None


class Source(BaseModel):
    id: str
    name: str
    state: Literal["never", "running", "succeeded", "failed", "blocked"]
    pages: int
    chunks: int
    last_success_at: datetime | None
    last_run: SyncRun | None  # the latest full sync; search refreshes only appear in recent_runs
    recent_runs: list[SyncRun]

    @classmethod
    def from_status(cls, status: SourceStatus) -> Source:
        return cls(
            id=status.source_id,
            name=status.name,
            state=status.state,  # type: ignore[arg-type]
            pages=status.pages,
            chunks=status.chunks,
            last_success_at=status.last_success_at,
            last_run=SyncRun.model_validate(status.last_run) if status.last_run else None,
            recent_runs=[SyncRun.model_validate(run) for run in status.recent_runs],
        )


class Hit(BaseModel):
    chunk_id: int
    source_id: str
    external_id: str
    title: str
    heading: str
    body: str  # the section text, without the breadcrumb line
    url: str
    version: int
    indexed_at: datetime
    score: float
    vector_rank: int | None
    keyword_rank: int | None
    freshness: str  # not checked, current, refreshed, removed, unverified
    checked_at: datetime | None

    @classmethod
    def from_hit(cls, hit: SearchHit) -> Hit:
        return cls(
            chunk_id=hit.chunk_id,
            source_id=hit.source_id,
            external_id=hit.external_id,
            title=hit.title,
            heading=hit.heading,
            body=hit.body,
            url=hit.url,
            version=hit.version,
            indexed_at=hit.indexed_at,
            score=hit.score,
            vector_rank=hit.vector_rank,
            keyword_rank=hit.keyword_rank,
            freshness=hit.freshness,
            checked_at=hit.checked_at,
        )


class SearchResults(BaseModel):
    query: str
    fresh: bool
    hits: list[Hit]


class ExcelLayout(BaseModel):
    signature: str
    sheets: list[str]  # every sheet sharing this column layout
    headers: list[str]
    selected: list[str]
    id_column: str | None
    configured: bool

    @classmethod
    def from_layout(cls, layout: Layout) -> ExcelLayout:
        return cls(
            signature=layout.signature,
            sheets=layout.sheets,
            headers=layout.headers,
            selected=layout.selected,
            id_column=layout.id_column,
            configured=layout.configured,
        )


class Workbook(BaseModel):
    storage: Literal["onedrive", "local"]
    item_id: str  # the Graph item id, or the file name inside the source's local folder
    name: str
    web_url: str
    last_modified: datetime | None

    @classmethod
    def from_ref(cls, ref: WorkbookRef) -> Workbook:
        return cls(
            storage=ref.storage,
            item_id=ref.item_id,
            name=ref.name,
            web_url=ref.url,
            last_modified=ref.last_modified,
        )


class WorkbookChoices(BaseModel):
    """What the dashboard offers in the picker, plus why OneDrive is missing from it if it failed."""

    workbooks: list[Workbook]
    onedrive_error: str | None


class ExcelSourceState(BaseModel):
    id: str
    state: Literal["not connected", "no workbook", "needs columns", "ready"]
    account: str | None
    workbook: Workbook | None
    layouts: list[ExcelLayout]
    onedrive_available: bool  # whether OneDrive is an option for this source
    local_dir: str | None  # the folder local workbooks are read from, if one is configured

    @classmethod
    def from_status(cls, status: ExcelStatus) -> ExcelSourceState:
        return cls(
            id=status.source_id,
            state=status.state,  # type: ignore[arg-type]
            account=status.account,
            workbook=Workbook.from_ref(status.workbook) if status.workbook else None,
            layouts=[ExcelLayout.from_layout(layout) for layout in status.layouts],
            onedrive_available=status.onedrive_available,
            local_dir=status.local_dir,
        )


class ColumnChoice(BaseModel):
    selected: list[str]
    id_column: str | None


class SpecRowOut(BaseModel):
    test_id: str
    sheet: str
    row: int
    markdown: str
    url: str
    checked_at: datetime

    @classmethod
    def from_row(cls, row: SpecRow) -> SpecRowOut:
        return cls(
            test_id=row.test_id,
            sheet=row.sheet,
            row=row.row,
            markdown=row.markdown,
            url=row.url,
            checked_at=row.checked_at,
        )


class FailureRequest(BaseModel):
    """A pasted test failure: the report, stack trace or error text, however much of it there is."""

    text: str
    limit: int = 5


class FailureEvidenceOut(BaseModel):
    """What the deterministic half of an investigation found, before any model is involved."""

    test_ids: list[str]
    ids_by_kind: dict[str, list[str]]
    query: str  # what the product docs were searched for
    spec_rows: list[SpecRowOut]  # the test's own specification, from Excel
    hits: list[Hit]  # the product spec, from the index
    notes: list[str]  # why a source contributed nothing, when it didn't
    gathered_at: datetime | None

    @classmethod
    def from_evidence(cls, evidence: FailureEvidence) -> FailureEvidenceOut:
        return cls(
            test_ids=evidence.test_ids,
            ids_by_kind=evidence.ids_by_kind,
            query=evidence.query,
            spec_rows=[SpecRowOut.from_row(row) for row in evidence.spec_rows],
            hits=[Hit.from_hit(hit) for hit in evidence.hits],
            notes=evidence.notes,
            gathered_at=evidence.gathered_at,
        )
