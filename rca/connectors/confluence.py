"""Confluence — release notes, runbooks, known issues, architecture decisions.

Confluence is queried with CQL rather than indexed, for two reasons. It changes
constantly, so an index is stale by definition; and the useful pages are found
by *metadata* — space, label, recency — far more reliably than by similarity.
"Which incident notes were written this week in the PLATFORM space" is a query,
not a search.

Pages are cached on disk with a TTL, so a re-run costs nothing and an outage of
the Confluence instance does not block an investigation that already has what it
needs.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from ..core.models import Evidence, EvidenceSource, FailureCluster, SourceQuery
from .base import CollectionContext, Connector

_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\n{3,}")


def html_to_text(html: str) -> str:
    """Confluence storage format to readable text, without a parser dependency."""
    text = re.sub(r"(?is)<(script|style).*?</\1>", "", html or "")
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|tr|h[1-6])>", "\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "• ", text)
    text = _TAG.sub("", text)
    for entity, char in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"')):
        text = text.replace(entity, char)
    return _WHITESPACE.sub("\n\n", text).strip()


class ConfluenceConnector(Connector):
    source = EvidenceSource.CONFLUENCE
    name = "confluence"
    order = 40

    def __init__(self, config) -> None:
        super().__init__(config)
        self.settings = config.sources.confluence
        self.cache_dir = config.resolve(self.settings.cache_dir)
        self._client: Any = None

    # ------------------------------------------------------------------ #

    def available(self) -> tuple[bool, str]:
        if not self.settings.enabled:
            return False, "disabled in config"
        if not self.settings.base_url:
            return False, "sources.confluence.base_url is not set"
        user = os.environ.get(self.settings.username_env)
        token = os.environ.get(self.settings.token_env)
        if not token:
            return False, f"${self.settings.token_env} is not set"
        if not user:
            return False, f"${self.settings.username_env} is not set"
        try:
            from atlassian import Confluence  # noqa: F401
        except ImportError:
            return False, "atlassian-python-api is not installed (pip install 'rca-copilot[connectors]')"
        try:
            self._get_client().get_all_spaces(limit=1)
            return True, f"connected to {self.settings.base_url}"
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}: {exc}"

    def _get_client(self):
        if self._client is None:
            from atlassian import Confluence

            self._client = Confluence(
                url=self.settings.base_url,
                username=os.environ.get(self.settings.username_env),
                password=os.environ.get(self.settings.token_env),
                cloud=True,
            )
        return self._client

    # ------------------------------------------------------------------ #

    def collect(
        self,
        query: SourceQuery,
        cluster: FailureCluster,
        context: CollectionContext,
    ) -> list[Evidence]:
        terms = (query.query or cluster.signature).strip()
        if not terms:
            return []

        cql = self._build_cql(terms, query)
        cached = self._cache_get(cql)
        if cached is not None:
            self._log(context, f"cache hit for '{terms[:40]}'")
            pages = cached
        else:
            try:
                pages = self._search(cql)
            except Exception as exc:  # noqa: BLE001
                self._warn(context, f"search failed: {type(exc).__name__}: {exc}")
                return []
            self._cache_put(cql, pages)

        if not pages:
            self._warn(context, f"no pages matched '{terms[:40]}'")
            return []

        self._log(context, f"{len(pages)} page(s) for '{terms[:40]}'")
        return [
            self._evidence(
                context,
                title=f"Confluence: {page['title']}",
                content=page["text"][:6000],
                uri=page.get("url", ""),
                score=0.6,
                space=page.get("space", ""),
                last_modified=page.get("modified", ""),
            )
            for page in pages
        ]

    def _build_cql(self, terms: str, query: SourceQuery) -> str:
        """Build a CQL query, narrowed by configured spaces and labels.

        Terms are quoted and sanitised — CQL injection through a test name is an
        unlikely attack but a very likely accident, since assertion text is full
        of quotes and parentheses.
        """
        words = [w for w in re.findall(r"[A-Za-z0-9_-]{3,}", terms)][:8]
        if not words:
            words = ["failure"]
        text_clause = " OR ".join(f'text ~ "{w}"' for w in words)
        clauses = [f"({text_clause})"]

        spaces = query.params.get("spaces") or self.settings.spaces
        if spaces:
            quoted = ", ".join(f'"{re.sub(chr(34), "", str(s))}"' for s in spaces)
            clauses.append(f"space in ({quoted})")

        labels = query.params.get("labels") or self.settings.labels
        if labels:
            quoted = ", ".join(f'"{re.sub(chr(34), "", str(label))}"' for label in labels)
            clauses.append(f"label in ({quoted})")

        clauses.append("type = page")
        return " AND ".join(clauses) + " ORDER BY lastmodified DESC"

    def _search(self, cql: str) -> list[dict[str, str]]:
        client = self._get_client()
        results = client.cql(cql, limit=self.settings.max_pages, expand="body.storage,space,version")
        pages: list[dict[str, str]] = []

        for item in (results or {}).get("results", []):
            content = item.get("content") or item
            page_id = content.get("id")
            if not page_id:
                continue
            body = (
                ((content.get("body") or {}).get("storage") or {}).get("value")
                or self._fetch_body(client, page_id)
            )
            pages.append(
                {
                    "id": str(page_id),
                    "title": str(content.get("title", "untitled")),
                    "text": html_to_text(body),
                    "space": str((content.get("space") or {}).get("key", "")),
                    "modified": str((content.get("version") or {}).get("when", "")),
                    "url": f"{self.settings.base_url.rstrip('/')}/wiki/spaces/"
                    f"{(content.get('space') or {}).get('key', '')}/pages/{page_id}",
                }
            )
        return pages

    def _fetch_body(self, client, page_id: str) -> str:
        try:
            page = client.get_page_by_id(page_id, expand="body.storage")
            return ((page.get("body") or {}).get("storage") or {}).get("value", "")
        except Exception:  # noqa: BLE001
            return ""

    # -- cache ----------------------------------------------------------- #

    def _cache_path(self, cql: str) -> Path:
        digest = hashlib.sha1(cql.encode("utf-8")).hexdigest()[:16]
        return self.cache_dir / f"{digest}.json"

    def _cache_get(self, cql: str) -> list[dict[str, str]] | None:
        path = self._cache_path(cql)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if time.time() - float(payload.get("cached_at", 0)) > self.settings.cache_ttl_s:
            return None
        return payload.get("pages")

    def _cache_put(self, cql: str, pages: list[dict[str, str]]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._cache_path(cql).write_text(
                json.dumps({"cached_at": time.time(), "cql": cql, "pages": pages}),
                encoding="utf-8",
            )
        except OSError:
            pass  # caching is an optimisation, never a requirement
