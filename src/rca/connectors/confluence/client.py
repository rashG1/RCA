"""Confluence Cloud connector: lists pages with their versions, and fetches a page's content as markdown.

Uses the REST API v2 with an API token (basic auth). Every request is a read.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any
from urllib.parse import urljoin

import httpx

from rca.config import ConfluenceSourceConfig
from rca.connectors.base import SourceDocument, SourceItem, SourceUnavailable
from rca.connectors.confluence.convert import storage_to_markdown

_RETRY_STATUSES = {429, 500, 502, 503, 504}


class ConfluenceConnector:
    source_type = "confluence"
    retries = 3
    retry_delay = 1.0  # seconds, doubled on each retry

    def __init__(self, config: ConfluenceSourceConfig, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.source_id = config.id
        self.display_name = f"Confluence · {', '.join(config.spaces)}"
        self._spaces = config.spaces
        self._base = config.url.rstrip("/")
        self._api = config.api  # endpoint paths, from rca.yaml
        self._http = httpx.AsyncClient(
            auth=(config.user, config.token.get_secret_value()),
            headers={"Accept": "application/json"},
            timeout=30,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def list_items(self) -> list[SourceItem]:
        items: list[SourceItem] = []
        for key in self._spaces:
            found = (await self._get(self._api.spaces, {"keys": key}))["results"]
            if not found:
                raise SourceUnavailable(f"Space {key} doesn't exist, or this account can't see it")
            space = found[0]
            space_pages = self._api.space_pages.format(space_id=space["id"])
            pages = await self._get_all(space_pages, {"status": "current", "limit": 250})
            by_id = {page["id"]: page for page in pages}
            for page in pages:
                is_home = page["id"] == space.get("homepageId")
                items.append(
                    SourceItem(
                        external_id=page["id"],
                        title=page["title"],
                        version=page["version"]["number"],
                        path=()
                        if is_home
                        else (space["name"], *_ancestor_titles(page, by_id, space.get("homepageId"))),
                        updated_at=_parse_time(page["version"].get("createdAt")),
                    )
                )
        return items

    async def fetch(self, item: SourceItem) -> SourceDocument | None:
        page_path = self._api.page.format(page_id=item.external_id)
        page = await self._get(page_path, {"body-format": "storage"}, missing_ok=True)
        if page is None or page.get("status") != "current":
            return None
        labels_path = self._api.page_labels.format(page_id=item.external_id)
        labels = await self._get_all(labels_path, {"limit": 250}, missing_ok=True)
        return SourceDocument(
            external_id=page["id"],
            title=page["title"],
            version=page["version"]["number"],
            path=item.path,
            updated_at=_parse_time(page["version"].get("createdAt")),
            url=self._base + page["_links"]["webui"],
            labels=tuple(sorted(label["name"] for label in labels)),
            markdown=storage_to_markdown(page["body"]["storage"]["value"]),
        )

    async def current_versions(self, external_ids: list[str]) -> dict[str, int]:
        versions: dict[str, int] = {}
        for start in range(0, len(external_ids), 100):
            batch = external_ids[start : start + 100]
            pages = await self._get_all(self._api.pages, {"id": ",".join(batch), "status": "current", "limit": 250})
            versions.update({page["id"]: page["version"]["number"] for page in pages})
        return versions

    async def _get_all(self, path: str, params: dict[str, Any], *, missing_ok: bool = False) -> list[dict[str, Any]]:
        """Every result of a paginated endpoint, following the `next` links."""
        results: list[dict[str, Any]] = []
        data = await self._get(path, params, missing_ok=missing_ok)
        while data is not None:
            results.extend(data["results"])
            next_link = data.get("_links", {}).get("next")
            data = await self._get(urljoin(self._base + "/", next_link)) if next_link else None
        return results

    async def _get(self, path: str, params: dict[str, Any] | None = None, *, missing_ok: bool = False) -> Any:
        """GET with retries. Returns None for 403/404 when missing_ok; raises SourceUnavailable otherwise."""
        url = path if path.startswith("http") else self._base + path
        for attempt in range(self.retries + 1):
            try:
                response = await self._http.get(url, params=params)
            except httpx.TransportError as error:
                if attempt == self.retries:
                    raise SourceUnavailable(f"Confluence is unreachable: {error}") from error
                await asyncio.sleep(self.retry_delay * 2**attempt)
                continue
            if response.status_code in _RETRY_STATUSES and attempt < self.retries:
                await asyncio.sleep(_retry_after(response, self.retry_delay * 2**attempt))
                continue
            if response.status_code in (403, 404) and missing_ok:
                return None
            if response.status_code == 401:
                raise SourceUnavailable("Confluence rejected the login. Check ATLASSIAN_EMAIL and ATLASSIAN_TOKEN.")
            if response.status_code in (404, 410):
                raise SourceUnavailable(
                    f"Confluence returned HTTP {response.status_code} for {path}. "
                    "If Atlassian changed its API, update `api:` for this source in rca.yaml."
                )
            if response.is_error:
                raise SourceUnavailable(f"Confluence returned HTTP {response.status_code} for {path}")
            return response.json()
        raise AssertionError("unreachable")


def _ancestor_titles(page: dict[str, Any], by_id: dict[str, dict[str, Any]], home_id: str | None) -> list[str]:
    """Titles of the page's parents, top first, leaving out the space home page."""
    titles: list[str] = []
    parent_id = page.get("parentId")
    while parent_id in by_id and parent_id != home_id and len(titles) < 50:
        parent = by_id[parent_id]
        titles.append(parent["title"])
        parent_id = parent.get("parentId")
    return titles[::-1]


def _parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _retry_after(response: httpx.Response, default: float) -> float:
    try:
        return min(float(response.headers.get("Retry-After", default)), 30.0)
    except ValueError:
        return default
