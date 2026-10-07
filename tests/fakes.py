"""Test doubles: an in-memory Confluence served through httpx.MockTransport, and a deterministic embedder."""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from dataclasses import dataclass, field

import httpx

from rca.index.embed import EmbeddingError

CLAIMING_SECTION = (
    "<h2>Claiming</h2><p>A verified member can claim a community giveaway. The giver then confirms the claim.</p>"
)


@dataclass
class FakePage:
    id: str
    title: str
    body: str  # storage format
    parent_id: str | None
    version: int = 1
    labels: list[str] = field(default_factory=list)
    visible: bool = True  # False: restricted, so the connector's account can't see it


class FakeConfluence:
    """Enough of the Confluence Cloud REST API v2 for the connector. Lists 2 pages per response to exercise paging."""

    base_url = "https://fake.atlassian.net/wiki"
    space = {"id": "100", "key": "FBZ", "name": "FreebyZone", "homepageId": "1"}

    def __init__(self) -> None:
        self.pages: dict[str, FakePage] = {}
        self.page_size = 2
        self.offline = False  # every request fails to connect
        self.fail_listing_after_first_page = False  # HTTP 500 part-way through the page listing
        self.delay = 0.0  # seconds added to every request
        self.body_fetches: list[str] = []  # ids of pages whose content was fetched
        self.api_prefix = "/api/v2"  # change it to simulate Atlassian moving the API

    @classmethod
    def freebyzone(cls) -> FakeConfluence:
        fake = cls()
        fake.add(
            "1", "FreebyZone", "<p>FreebyZone is a web platform for free stuff and huge offers.</p>", parent_id=None
        )
        fake.add(
            "2",
            "Business rules",
            "<h2>Rules</h2><table><tbody>"
            "<tr><th>ID</th><th>Rule</th><th>Value</th></tr>"
            "<tr><td>BR-01</td><td>Maximum claims per member per day</td><td>3</td></tr>"
            "<tr><td>BR-03</td><td>Minimum discount for the Huge offer badge</td><td>50%</td></tr>"
            "</tbody></table>",
            labels=["spec"],
        )
        fake.add(
            "3",
            "Freebies",
            CLAIMING_SECTION + "<h2>Pickup</h2><p>The claimer picks the item up within 48 hours.</p>",
            labels=["spec"],
        )
        fake.add("4", "Deals", "<h2>Discount</h2><p>The discount is rounded down to a whole percent.</p>")
        fake.add(
            "5",
            "Runbook",
            "<h2>Login API</h2><p>Sign in with POST /api/v1/auth/login.</p>"
            "<h2>Database</h2><p>The database port is 5432.</p>"
            "<h2>Troubleshooting</h2><p>Restart the worker when alert emails stop arriving.</p>",
        )
        return fake

    # Changes, as a Confluence editor would make them.

    def add(
        self, page_id: str, title: str, body: str, parent_id: str | None = "1", labels: list[str] | None = None
    ) -> None:
        self.pages[page_id] = FakePage(page_id, title, body, parent_id, labels=labels or [])

    def edit(self, page_id: str, *, title: str | None = None, body: str | None = None) -> None:
        page = self.pages[page_id]
        page.title = title or page.title
        page.body = body if body is not None else page.body
        page.version += 1

    def move(self, page_id: str, parent_id: str) -> None:
        self.pages[page_id].parent_id = parent_id  # Confluence doesn't add a version for a move

    def delete(self, page_id: str) -> None:
        del self.pages[page_id]

    def restrict(self, page_id: str) -> None:
        self.pages[page_id].visible = False

    # The API.

    async def handle(self, request: httpx.Request) -> httpx.Response:
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.offline:
            raise httpx.ConnectError("offline", request=request)
        path = request.url.path.removeprefix("/wiki")
        if not path.startswith(self.api_prefix):
            return httpx.Response(404)
        path = path.removeprefix(self.api_prefix)
        params = request.url.params
        visible = [page for page in self.pages.values() if page.visible]

        if path == "/spaces":
            return _json({"results": [self.space] if params.get("keys") == self.space["key"] else []})
        if path == f"/spaces/{self.space['id']}/pages":
            start = int(params.get("cursor", "0"))
            if start and self.fail_listing_after_first_page:
                return httpx.Response(500)
            end = start + self.page_size
            next_page = f"/wiki{self.api_prefix}/spaces/{self.space['id']}/pages?cursor={end}"
            links = {"next": next_page} if end < len(visible) else {}
            return _json({"results": [self._summary(page) for page in visible[start:end]], "_links": links})
        if path == "/pages":
            wanted = set(params.get("id", "").split(","))
            return _json({"results": [self._summary(page) for page in visible if page.id in wanted], "_links": {}})
        match = re.fullmatch(r"/pages/(\w+)(/labels)?", path)
        if match:
            page = self.pages.get(match.group(1))
            if page is None or not page.visible:
                return httpx.Response(404)
            if match.group(2):
                return _json({"results": [{"name": label} for label in page.labels], "_links": {}})
            self.body_fetches.append(page.id)
            webui = {"webui": f"/spaces/FBZ/pages/{page.id}"}
            return _json({**self._summary(page), "body": {"storage": {"value": page.body}}, "_links": webui})
        return httpx.Response(404)

    @staticmethod
    def _summary(page: FakePage) -> dict[str, object]:
        return {
            "id": page.id,
            "title": page.title,
            "parentId": page.parent_id,
            "status": "current",
            "version": {"number": page.version, "createdAt": "2026-10-01T10:00:00Z"},
        }


def _json(data: object) -> httpx.Response:
    return httpx.Response(200, json=data)


class FakeEmbedder:
    """Bag-of-words vectors, so texts that share words are close. Records what it embeds; can be switched off."""

    model = "fake-embed"

    def __init__(self) -> None:
        self.embedded: list[str] = []
        self.down = False

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.down:
            raise EmbeddingError("The fake embedder is down")
        self.embedded.extend(texts)
        return [_vector(text) for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        if self.down:
            raise EmbeddingError("The fake embedder is down")
        return _vector(text)

    async def aclose(self) -> None:
        pass


def _vector(text: str) -> list[float]:
    vector = [0.0] * 768
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % 768] += 1.0
    norm = math.sqrt(sum(x * x for x in vector))
    if not norm:
        vector[0], norm = 1.0, 1.0
    return [x / norm for x in vector]
