"""The dashboard's Excel endpoints: sign-in, workbook picking, column choice and the live lookup."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from rca.runtime import Runtime
from rca.sources.excel import ExcelSource
from rca.web.app import create_app
from tests.excel_fakes import FakeGraph

SPEC_COLUMNS = ["Test ID", "Scenario", "Steps"]


@pytest.fixture
def app(runtime: Runtime, excel: ExcelSource) -> FastAPI:
    runtime.excel["excel_specs"] = excel
    return create_app(runtime)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def sign_in(client: httpx.AsyncClient, app: FastAPI) -> None:
    """Walk the real sign-in handshake: ask for the URL, then come back through the callback."""
    url = (await client.get("/api/excel/excel_specs/sign-in")).json()["url"]
    state = url.split("state=")[1].split("&")[0]
    response = await client.get(
        "/api/excel/callback", params={"state": state, "code": "auth-code"}, follow_redirects=False
    )
    assert response.status_code == 307 and response.headers["location"] == "/?excel=connected"


async def pick_and_configure(client: httpx.AsyncClient, app: FastAPI) -> str:
    await sign_in(client, app)
    layouts = (await client.post("/api/excel/excel_specs/workbook", params={"item_id": FakeGraph.item_id})).json()
    specs = next(layout for layout in layouts if "Test ID" in layout["headers"])
    body = {"selected": SPEC_COLUMNS, "id_column": "Test ID"}
    assert (await client.put(f"/api/excel/excel_specs/layouts/{specs['signature']}", json=body)).status_code == 200
    return specs["signature"]


async def test_a_fresh_source_needs_connecting(client: httpx.AsyncClient) -> None:
    sources = (await client.get("/api/excel")).json()
    assert [(s["id"], s["state"], s["account"]) for s in sources] == [("excel_specs", "not connected", None)]


async def test_sign_in_url_carries_a_one_time_state(client: httpx.AsyncClient) -> None:
    first = (await client.get("/api/excel/excel_specs/sign-in")).json()["url"]
    second = (await client.get("/api/excel/excel_specs/sign-in")).json()["url"]
    assert "login.microsoftonline.com" in first and first != second


async def test_the_callback_connects_the_account(client: httpx.AsyncClient, app: FastAPI) -> None:
    await sign_in(client, app)
    source = (await client.get("/api/excel")).json()[0]
    assert (source["state"], source["account"]) == ("no workbook", FakeGraph.account)


async def test_a_forged_callback_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/excel/callback", params={"state": "made-up", "code": "x"})
    assert response.status_code == 400 and "expired" in response.json()["detail"]


async def test_a_cancelled_sign_in_comes_back_with_the_reason(client: httpx.AsyncClient) -> None:
    url = (await client.get("/api/excel/excel_specs/sign-in")).json()["url"]
    state = url.split("state=")[1].split("&")[0]
    response = await client.get(
        "/api/excel/callback",
        params={"state": state, "error_description": "user cancelled"},
        follow_redirects=False,
    )
    assert response.status_code == 307 and "cancelled" in response.headers["location"]


async def test_the_workbook_picker_lists_files(client: httpx.AsyncClient, app: FastAPI) -> None:
    await sign_in(client, app)
    choices = (await client.get("/api/excel/excel_specs/workbooks")).json()
    assert [(w["name"], w["storage"]) for w in choices["workbooks"]] == [("E2E Test Specs.xlsx", "onedrive")]
    assert choices["onedrive_error"] is None


async def test_choosing_a_workbook_returns_grouped_layouts(client: httpx.AsyncClient, app: FastAPI) -> None:
    await sign_in(client, app)
    layouts = (await client.post("/api/excel/excel_specs/workbook", params={"item_id": FakeGraph.item_id})).json()
    assert len(layouts) == 2  # 29 sheets, 2 layouts
    assert [len(layout["sheets"]) for layout in layouts] == [24, 5]
    assert all(layout["configured"] is False for layout in layouts)


async def test_choosing_columns_makes_the_source_ready(client: httpx.AsyncClient, app: FastAPI) -> None:
    await pick_and_configure(client, app)
    source = (await client.get("/api/excel")).json()[0]
    assert source["state"] == "ready"
    specs = next(layout for layout in source["layouts"] if layout["configured"])
    assert specs["selected"] == SPEC_COLUMNS and specs["id_column"] == "Test ID"


async def test_a_bad_column_choice_is_refused(client: httpx.AsyncClient, app: FastAPI) -> None:
    signature = await pick_and_configure(client, app)
    body = {"selected": ["Test ID", "Nope"], "id_column": "Test ID"}
    response = await client.put(f"/api/excel/excel_specs/layouts/{signature}", json=body)
    assert response.status_code == 422 and "aren't in the sheet" in response.json()["detail"]


async def test_an_unknown_layout_is_not_found(client: httpx.AsyncClient, app: FastAPI) -> None:
    await pick_and_configure(client, app)
    body = {"selected": SPEC_COLUMNS, "id_column": "Test ID"}
    assert (await client.put("/api/excel/excel_specs/layouts/nope", json=body)).status_code == 404


async def test_lookup_returns_the_rows_for_the_given_ids(client: httpx.AsyncClient, app: FastAPI) -> None:
    await pick_and_configure(client, app)
    rows = (await client.get("/api/excel/excel_specs/lookup", params={"ids": "E2E-FRB-04,E2E-AUTH-01"})).json()
    assert [row["test_id"] for row in rows] == ["E2E-FRB-04", "E2E-AUTH-01"]
    assert "Daily claim limit" in rows[0]["markdown"] and rows[0]["sheet"] == "Cart"


async def test_lookup_needs_at_least_one_id(client: httpx.AsyncClient, app: FastAPI) -> None:
    await pick_and_configure(client, app)
    assert (await client.get("/api/excel/excel_specs/lookup", params={"ids": ""})).status_code == 422


async def test_an_expired_sign_in_is_reported_as_needing_reconnection(
    client: httpx.AsyncClient, app: FastAPI, excel: ExcelSource, graph: FakeGraph
) -> None:
    await pick_and_configure(client, app)
    graph.refresh_fails = True
    excel.graph.forget_token()
    response = await client.get("/api/excel/excel_specs/lookup", params={"ids": "E2E-FRB-04"})
    assert response.status_code == 409 and "Connect the account again" in response.json()["detail"]


async def test_graph_being_down_is_a_bad_gateway(client: httpx.AsyncClient, app: FastAPI, graph: FakeGraph) -> None:
    await pick_and_configure(client, app)
    graph.offline = True
    response = await client.get("/api/excel/excel_specs/lookup", params={"ids": "E2E-FRB-04"})
    assert response.status_code == 502 and "unreachable" in response.json()["detail"]


async def test_an_unknown_source_is_not_found(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/excel/nope/workbooks")).status_code == 404
    assert (await client.get("/api/excel/nope/sign-in")).status_code == 404
