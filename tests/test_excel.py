"""The Excel live source: sign-in, layout discovery and grouping, column choices, and batched lookup."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import httpx
import pytest
from openpyxl import Workbook, load_workbook
from pydantic import SecretStr

from rca.config import ExcelSourceConfig
from rca.sources.excel import ExcelSource, GraphError
from rca.sources.excel.sheets import column_letter, group_by_layout, row_to_markdown, signature_of
from tests.excel_fakes import FakeGraph

SPEC_COLUMNS = ["Test ID", "Scenario", "Steps"]


async def connect_account(excel: ExcelSource) -> str:
    """Sign in the way the dashboard does: get the URL (and its PKCE verifier), then redeem the code."""
    _, verifier = excel.graph.authorize_url("state-123")
    return await excel.graph.connect("auth-code", verifier)


async def connected(excel: ExcelSource) -> ExcelSource:
    """An account signed in and a workbook picked, as the dashboard would leave it."""
    await connect_account(excel)
    await excel.pick_workbook(FakeGraph.item_id)
    return excel


async def configured(excel: ExcelSource) -> ExcelSource:
    """...plus the spec layout's columns chosen, with Test ID as the id column."""
    await connected(excel)
    specs = next(layout for layout in await excel.layouts() if "Test ID" in layout.headers)
    await excel.save_columns(specs.signature, SPEC_COLUMNS, "Test ID")
    return excel


# --- Pure sheet logic, no network ---


def test_sheets_with_the_same_headers_share_one_layout() -> None:
    layouts = group_by_layout(
        {
            "Login": ["Test ID", "Scenario"],
            "Cart": ["Test ID", "Scenario"],
            "Admin_01": ["TC_ID", "Description"],
            "Empty": ["", "  "],
        }
    )
    assert [sorted(layout.sheets) for layout in layouts] == [["Cart", "Login"], ["Admin_01"]]
    assert "Empty" not in [sheet for layout in layouts for sheet in layout.sheets]


def test_header_signature_ignores_case_and_padding() -> None:
    assert signature_of(["Test ID", "Scenario"]) == signature_of(["test id", " SCENARIO "])
    assert signature_of(["Test ID"]) != signature_of(["TC_ID"])


def test_column_letters_pass_z() -> None:
    assert [column_letter(i) for i in (0, 25, 26, 27)] == ["A", "Z", "AA", "AB"]


def test_a_row_becomes_readable_markdown() -> None:
    layout = group_by_layout({"Login": ["Test ID", "Scenario", "Steps", "Owner"]})[0]
    layout.selected, layout.id_column = ["Test ID", "Scenario", "Owner"], "Test ID"
    markdown = row_to_markdown(layout, ["E2E-AUTH-01", "Sign up", "ignored step text", "ana"])
    assert markdown == "## E2E-AUTH-01\n\n**Scenario:** Sign up\n\n**Owner:** ana"  # Steps wasn't selected


# --- Sign-in ---


async def test_connecting_stores_the_account_and_a_refresh_token(excel: ExcelSource, pool: asyncpg.Pool) -> None:
    assert await excel.graph.account() is None
    label = await connect_account(excel)
    assert label == FakeGraph.account
    row = await pool.fetchrow(
        "SELECT refresh_token, account_label FROM ms_credentials WHERE source_id = $1", "excel_specs"
    )
    assert row["refresh_token"] == "fake-refresh-token" and row["account_label"] == FakeGraph.account


async def test_the_authorize_url_asks_for_offline_access(excel: ExcelSource) -> None:
    url, verifier = excel.graph.authorize_url("state-123")
    assert len(verifier) >= 43  # PKCE needs at least 43 characters
    assert "code_challenge_method=S256" in url
    assert url.startswith("https://login.microsoftonline.com/common/oauth2/v2.0/authorize?")
    assert "offline_access" in url and "state=state-123" in url and "response_type=code" in url


async def test_an_expired_sign_in_asks_the_user_to_reconnect(excel: ExcelSource, graph: FakeGraph) -> None:
    await configured(excel)
    graph.refresh_fails = True
    excel.graph.forget_token()  # as if the cached access token had expired
    with pytest.raises(GraphError) as error:
        await excel.lookup(["E2E-FRB-04"])
    assert error.value.reconnect is True


async def test_a_public_client_proves_itself_with_pkce_not_a_secret(excel: ExcelSource, graph: FakeGraph) -> None:
    """Our app is registered as a public client (the only platform allowing an http loopback redirect)."""
    await connect_account(excel)
    form = graph.token_forms[0]
    assert "client_secret" not in form
    assert form["code_verifier"] and form["grant_type"] == "authorization_code"


async def test_a_confidential_client_still_sends_its_secret(
    excel_config: ExcelSourceConfig, graph: FakeGraph, pool: asyncpg.Pool
) -> None:
    """An app registered on Azure's Web platform has a secret, and it is used when configured."""
    with_secret = excel_config.model_copy(update={"client_secret": SecretStr("app-secret")})
    source = ExcelSource(with_secret, pool, transport=httpx.MockTransport(graph.handle))
    try:
        await connect_account(source)
    finally:
        await source.aclose()
    assert graph.token_forms[0]["client_secret"] == "app-secret"


async def test_using_the_source_before_connecting_says_so(excel: ExcelSource) -> None:
    with pytest.raises(GraphError, match="No Microsoft account is connected"):
        await excel.graph.search_workbooks()


# --- Picking a workbook and discovering layouts ---


async def test_the_workbook_picker_lists_excel_files_and_skips_other_types(excel: ExcelSource) -> None:
    await connect_account(excel)
    items = await excel.graph.search_workbooks()
    assert [item.name for item in items] == ["E2E Test Specs.xlsx"]  # the .docx is left out, duplicates merged


async def test_the_picker_finds_a_file_missing_from_the_recent_listing(excel: ExcelSource, graph: FakeGraph) -> None:
    """A just-uploaded file can be absent from `recent`, so the drive's own contents are listed too."""
    await connect_account(excel)
    graph.recent_fails = True
    assert [item.name for item in await excel.graph.search_workbooks()] == ["E2E Test Specs.xlsx"]


async def test_the_picker_can_filter_by_name(excel: ExcelSource) -> None:
    await connect_account(excel)
    assert len(await excel.graph.search_workbooks("E2E")) == 1
    assert await excel.graph.search_workbooks("nothing matches this") == []


async def test_a_blank_display_name_falls_back_to_the_address(excel: ExcelSource, graph: FakeGraph) -> None:
    """Some personal accounts have no display name set; storing whitespace would show an empty card."""
    graph.account = " "
    assert await connect_account(excel) == "bot@example.com"


async def test_the_picker_still_works_when_shared_files_are_unavailable(excel: ExcelSource, graph: FakeGraph) -> None:
    await connect_account(excel)
    graph.shared_fails = True
    assert len(await excel.graph.search_workbooks()) == 1


async def test_picking_a_workbook_groups_29_sheets_into_2_layouts(excel: ExcelSource) -> None:
    layouts = await (await connected(excel)).layouts()
    assert len(layouts) == 2
    biggest, smallest = layouts  # ordered by how many sheets share the layout
    assert len(biggest.sheets) == 24 and biggest.headers == ["TC_ID", "Description", "Priority", "Tester"]
    assert len(smallest.sheets) == 5 and smallest.headers[:2] == ["Test ID", "Scenario"]
    assert [layout.configured for layout in layouts] == [False, False]


async def test_discovery_reads_headers_in_two_batched_calls(excel: ExcelSource, graph: FakeGraph) -> None:
    await connect_account(excel)
    graph.requests.clear()
    await excel.pick_workbook(FakeGraph.item_id)
    batches = [request for request in graph.requests if request.startswith("POST")]
    assert batches == ["POST /$batch(20)", "POST /$batch(9)"]  # 29 sheets, 20 per batch


async def test_rediscovery_keeps_the_columns_already_chosen(excel: ExcelSource) -> None:
    await configured(excel)
    layouts = await excel.discover()
    specs = next(layout for layout in layouts if "Test ID" in layout.headers)
    assert specs.selected == SPEC_COLUMNS and specs.id_column == "Test ID"


# --- Choosing columns ---


async def test_saving_columns_marks_the_layout_ready(excel: ExcelSource) -> None:
    await configured(excel)
    status = await excel.status()
    assert status.state == "ready" and status.account == FakeGraph.account
    assert status.workbook is not None and status.workbook.name == "E2E Test Specs.xlsx"


async def test_a_column_that_is_not_in_the_sheet_is_rejected(excel: ExcelSource) -> None:
    await connected(excel)
    specs = next(layout for layout in await excel.layouts() if "Test ID" in layout.headers)
    with pytest.raises(ValueError, match="aren't in the sheet"):
        await excel.save_columns(specs.signature, ["Test ID", "Nope"], "Test ID")


async def test_the_id_column_must_be_selected(excel: ExcelSource) -> None:
    await connected(excel)
    specs = next(layout for layout in await excel.layouts() if "Test ID" in layout.headers)
    with pytest.raises(ValueError, match="must be one of the selected columns"):
        await excel.save_columns(specs.signature, ["Scenario"], "Test ID")


async def test_status_walks_through_each_step(excel: ExcelSource) -> None:
    assert (await excel.status()).state == "not connected"
    await connect_account(excel)
    assert (await excel.status()).state == "no workbook"
    await excel.pick_workbook(FakeGraph.item_id)
    assert (await excel.status()).state == "needs columns"
    await configured(excel)
    assert (await excel.status()).state == "ready"


# --- The batched lookup an investigation uses ---


async def test_lookup_returns_only_the_rows_for_the_failed_tests(excel: ExcelSource) -> None:
    await configured(excel)
    rows = await excel.lookup(["E2E-FRB-04", "E2E-AUTH-02"])
    assert [(row.test_id, row.sheet, row.row) for row in rows] == [
        ("E2E-FRB-04", "Cart", 2),
        ("E2E-AUTH-02", "Login", 3),
    ]
    assert "**Scenario:** Daily claim limit" in rows[0].markdown
    assert "**Owner:**" not in rows[0].markdown  # Owner wasn't selected
    assert rows[0].url.endswith(".xlsx") and rows[0].checked_at is not None


async def test_lookup_ignores_unknown_ids_and_duplicates(excel: ExcelSource) -> None:
    await configured(excel)
    rows = await excel.lookup(["E2E-FRB-04", "E2E-FRB-04", "NOPE-1"])
    assert [row.test_id for row in rows] == ["E2E-FRB-04"]


async def test_lookup_skips_layouts_without_an_id_column(excel: ExcelSource) -> None:
    await configured(excel)  # only the spec layout is configured; the 24 Admin sheets are not
    assert await excel.lookup(["ADM-1"]) == []


async def test_a_second_lookup_reuses_the_cached_id_map(excel: ExcelSource, graph: FakeGraph) -> None:
    await configured(excel)
    await excel.lookup(["E2E-FRB-04"])
    graph.requests.clear()
    await excel.lookup(["E2E-AUTH-01"])
    # One metadata check for the file version, then one batch for the single row. No id-column re-read.
    assert graph.requests == [f"GET /me/drive/items/{FakeGraph.item_id}", "POST /$batch(1)"]


async def test_editing_the_workbook_rebuilds_the_id_map(excel: ExcelSource, graph: FakeGraph) -> None:
    await configured(excel)
    await excel.lookup(["E2E-FRB-04"])
    graph.edit("Cart", 0, ["E2E-FRB-04", "Daily claim limit (updated)", "Claim 4 times", "bo", "fail"])
    rows = await excel.lookup(["E2E-FRB-04"])
    assert "updated" in rows[0].markdown


async def test_lookup_before_a_workbook_is_picked_says_so(excel: ExcelSource) -> None:
    await connect_account(excel)
    with pytest.raises(GraphError, match="No workbook chosen"):
        await excel.lookup(["E2E-FRB-04"])


# --- Local workbooks, as an alternative to OneDrive ---


@pytest.fixture
def local_config(tmp_path: Path, excel_config: ExcelSourceConfig) -> ExcelSourceConfig:
    """A source with only a local folder: no Graph credentials at all."""
    return excel_config.model_copy(update={"local_dir": tmp_path, "client_id": None})


@pytest.fixture
async def local_excel(local_config: ExcelSourceConfig, pool: asyncpg.Pool) -> AsyncIterator[ExcelSource]:
    source = ExcelSource(local_config, pool)
    yield source
    await source.aclose()


def write_workbook(folder: Path, name: str = "specs.xlsx") -> Path:
    """A two-layout workbook on disk, mirroring what the OneDrive fake serves."""
    book = Workbook()
    del book[book.sheetnames[0]]  # drop the default sheet a new workbook starts with
    specs = book.create_sheet("Login")
    specs.append(["Test ID", "Scenario", "Steps"])
    specs.append(["E2E-AUTH-01", "Sign up and verify", "Open /signup, submit, click the email link"])
    admin = book.create_sheet("Admin_01")
    admin.append(["TC_ID", "Description"])
    admin.append(["ADM-1", "Moderator hides a listing"])
    path = folder / name
    book.save(path)
    return path


async def configure_local(excel: ExcelSource) -> ExcelSource:
    await excel.pick_workbook("specs.xlsx", storage="local")
    specs = next(layout for layout in await excel.layouts() if "Test ID" in layout.headers)
    await excel.save_columns(specs.signature, ["Test ID", "Scenario", "Steps"], "Test ID")
    return excel


async def test_a_local_folder_needs_no_sign_in(local_excel: ExcelSource, tmp_path: Path) -> None:
    write_workbook(tmp_path)
    status = await local_excel.status()
    assert status.state == "no workbook"  # not "not connected": a local file needs no account
    assert status.local_dir == str(tmp_path) and status.onedrive_available is False


async def test_the_picker_lists_local_spreadsheets(local_excel: ExcelSource, tmp_path: Path) -> None:
    write_workbook(tmp_path)
    (tmp_path / "notes.docx").write_text("not a spreadsheet")
    (tmp_path / "~$specs.xlsx").write_text("an Excel lock file")
    refs, failure = await local_excel.available_workbooks()
    assert [(ref.name, ref.storage) for ref in refs] == [("specs.xlsx", "local")]
    assert failure is None


async def test_a_local_workbook_is_grouped_and_looked_up(local_excel: ExcelSource, tmp_path: Path) -> None:
    write_workbook(tmp_path)
    await configure_local(local_excel)
    assert (await local_excel.status()).state == "ready"
    rows = await local_excel.lookup(["E2E-AUTH-01"])
    assert [(row.test_id, row.sheet, row.row) for row in rows] == [("E2E-AUTH-01", "Login", 2)]
    assert "**Scenario:** Sign up and verify" in rows[0].markdown


async def test_editing_a_local_workbook_is_picked_up(local_excel: ExcelSource, tmp_path: Path) -> None:
    path = write_workbook(tmp_path)
    await configure_local(local_excel)
    await local_excel.lookup(["E2E-AUTH-01"])

    book = load_workbook(path)
    book["Login"].cell(row=2, column=2, value="Sign up and verify (updated)")
    book.save(path)
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 10))  # a later write, without waiting for the clock

    rows = await local_excel.lookup(["E2E-AUTH-01"])
    assert "updated" in rows[0].markdown


async def test_a_file_outside_the_folder_is_refused(local_excel: ExcelSource, tmp_path: Path) -> None:
    write_workbook(tmp_path)
    with pytest.raises(GraphError, match="isn't a spreadsheet"):
        await local_excel.pick_workbook("../../../secrets.xlsx", storage="local")


async def test_a_local_only_source_offers_no_onedrive(local_excel: ExcelSource, tmp_path: Path) -> None:
    write_workbook(tmp_path)
    refs, failure = await local_excel.available_workbooks()
    assert failure is None  # no credentials configured, so nothing to report as broken
    assert all(ref.storage == "local" for ref in refs)


async def test_both_storages_appear_together(excel: ExcelSource, tmp_path: Path) -> None:
    """A source with credentials and a folder offers both, so the dashboard can show one list."""
    write_workbook(tmp_path)
    excel._config = excel._config.model_copy(update={"local_dir": tmp_path})
    await connect_account(excel)
    refs, failure = await excel.available_workbooks()
    assert sorted({ref.storage for ref in refs}) == ["local", "onedrive"]
    assert failure is None


async def test_local_files_still_listed_when_onedrive_fails(
    excel: ExcelSource, tmp_path: Path, graph: FakeGraph
) -> None:
    """Graph being down must not hide the local files; the dashboard shows both the list and the reason."""
    write_workbook(tmp_path)
    excel._config = excel._config.model_copy(update={"local_dir": tmp_path})
    await connect_account(excel)
    graph.offline = True
    refs, failure = await excel.available_workbooks()
    assert [ref.storage for ref in refs] == ["local"]
    assert failure is not None and "unreachable" in failure
