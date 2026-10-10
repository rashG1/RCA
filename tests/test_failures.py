"""Gathering evidence for a failing test: id extraction, the search query, and both sources together."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from rca.config import LinkPatterns
from rca.failures import find_ids, gather, search_query
from rca.runtime import Runtime
from rca.sources.excel import ExcelSource
from rca.web.app import create_app
from tests.excel_fakes import FakeGraph

# A Playwright failure as it actually arrives, stack frames and all.
PLAYWRIGHT_FAILURE = """
  1) [chromium] › freebies/claim-limit.spec.ts:24:3 › E2E-FRB-04 the fourth claim in one day is blocked

    Error: expect(received).toBeVisible()

    Expected: visible
    Received: hidden

      29 |   await page.getByTestId('claim-button').click()
    > 31 |   await expect(page.getByTestId('toast')).toBeVisible()
         |                                           ^
        at /home/runner/work/freebyzone/e2e/tests/freebies/claim-limit.spec.ts:31:48
        at node_modules/@playwright/test/lib/worker.js:122:7

    Call log: waiting for getByTestId('toast')
"""


@pytest.fixture
async def ready_excel(runtime: Runtime, excel: ExcelSource) -> AsyncIterator[ExcelSource]:
    """An Excel source signed in, pointed at a workbook, with the spec layout's columns chosen."""
    _, verifier = excel.graph.authorize_url("state")
    await excel.graph.connect("auth-code", verifier)
    await excel.pick_workbook(FakeGraph.item_id)
    specs = next(layout for layout in await excel.layouts() if "Test ID" in layout.headers)
    await excel.save_columns(specs.signature, ["Test ID", "Scenario", "Steps"], "Test ID")
    runtime.excel["excel_specs"] = excel
    yield excel


@pytest.fixture
async def client(runtime: Runtime, ready_excel: ExcelSource) -> AsyncIterator[httpx.AsyncClient]:
    app: FastAPI = create_app(runtime)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


# --- Reading ids out of a pasted failure ---


def test_each_id_kind_is_recognised_once() -> None:
    text = "E2E-FRB-04 failed. Rule BR-01, requirement FR-FRB-05, ticket FBZ-150."
    assert find_ids(text, LinkPatterns()) == {
        "test_case": ["E2E-FRB-04"],
        "requirement": ["FR-FRB-05"],
        "rule": ["BR-01"],
        "jira": ["FBZ-150"],  # not FRB-04, which only looks like a key inside the longer test id
    }


def test_ids_are_found_in_a_real_playwright_report() -> None:
    assert find_ids(PLAYWRIGHT_FAILURE, LinkPatterns())["test_case"] == ["E2E-FRB-04"]


def test_a_repeated_id_is_reported_once_in_order() -> None:
    found = find_ids("E2E-AL-01 then E2E-FRB-04 then E2E-AL-01 again", LinkPatterns())
    assert found["test_case"] == ["E2E-AL-01", "E2E-FRB-04"]


def test_patterns_can_be_changed_for_another_convention() -> None:
    testrail = LinkPatterns(test_case=r"(?<![\w-])C\d+(?![\w-])")
    assert find_ids("case C1234 failed", testrail)["test_case"] == ["C1234"]


def test_the_query_leads_with_ids_and_drops_stack_noise() -> None:
    ids = find_ids(PLAYWRIGHT_FAILURE, LinkPatterns())
    query = search_query(PLAYWRIGHT_FAILURE, ids)
    assert query.startswith("E2E-FRB-04")
    assert "toBeVisible" in query  # the error itself is kept
    assert "node_modules" not in query and "at /home/runner" not in query  # the frames are not
    assert len(query) <= 400


# --- Both sources together ---


async def test_evidence_brings_the_test_spec_and_the_product_spec(runtime: Runtime, ready_excel: ExcelSource) -> None:
    await runtime.sync("specs", trigger="test")  # index the Confluence pages the fake serves
    evidence = await gather(runtime, PLAYWRIGHT_FAILURE)

    assert evidence.test_ids == ["E2E-FRB-04"]
    assert [row.test_id for row in evidence.spec_rows] == ["E2E-FRB-04"]
    assert "Daily claim limit" in evidence.spec_rows[0].markdown
    assert evidence.hits, "the product docs should contribute something"
    assert evidence.gathered_at is not None


async def test_evidence_explains_an_unrecognised_test_id(runtime: Runtime, ready_excel: ExcelSource) -> None:
    evidence = await gather(runtime, "Error: everything broke, with no id anywhere")
    assert evidence.test_ids == []
    assert evidence.spec_rows == []
    assert any("No test id was recognised" in note for note in evidence.notes)


async def test_evidence_says_when_a_known_id_has_no_row(runtime: Runtime, ready_excel: ExcelSource) -> None:
    evidence = await gather(runtime, "E2E-NOPE-99 failed")
    assert evidence.test_ids == ["E2E-NOPE-99"]
    assert any("No spreadsheet row" in note for note in evidence.notes)


async def test_the_product_spec_still_arrives_when_excel_is_down(
    runtime: Runtime, ready_excel: ExcelSource, graph: FakeGraph
) -> None:
    await runtime.sync("specs", trigger="test")
    graph.offline = True
    evidence = await gather(runtime, PLAYWRIGHT_FAILURE)
    assert evidence.spec_rows == []
    assert any("unreachable" in note for note in evidence.notes)
    assert evidence.hits, "one source failing must not lose the other"


# --- The endpoint the page calls ---


async def test_the_endpoint_returns_both_halves(client: httpx.AsyncClient, runtime: Runtime) -> None:
    await runtime.sync("specs", trigger="test")
    body = {"text": PLAYWRIGHT_FAILURE}
    evidence = (await client.post("/api/failures/evidence", json=body)).json()

    assert evidence["test_ids"] == ["E2E-FRB-04"]
    assert evidence["ids_by_kind"]["test_case"] == ["E2E-FRB-04"]
    assert [row["test_id"] for row in evidence["spec_rows"]] == ["E2E-FRB-04"]
    assert evidence["hits"] and evidence["query"].startswith("E2E-FRB-04")


async def test_the_endpoint_needs_some_text(client: httpx.AsyncClient) -> None:
    assert (await client.post("/api/failures/evidence", json={})).status_code == 422
