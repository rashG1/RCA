"""A shared httpx transport that retries connection errors and 429/5xx responses, with backoff.

Wrap it around the default transport (or a test transport) so every outbound client — Confluence, Ollama, later
sources — shares one retry policy instead of each writing its own loop.
"""

from __future__ import annotations

import asyncio

import httpx

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER = 30.0  # seconds; caps a server's Retry-After so one slow response can't stall a sync for long


class RetryTransport(httpx.AsyncBaseTransport):
    def __init__(self, wrapped: httpx.AsyncBaseTransport | None = None, retries: int = 3, delay: float = 1.0) -> None:
        self._wrapped = wrapped or httpx.AsyncHTTPTransport()
        self._retries = retries
        self._delay = delay  # seconds before the first retry; doubles each attempt

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        for attempt in range(self._retries + 1):
            try:
                response = await self._wrapped.handle_async_request(request)
            except httpx.TransportError:
                if attempt == self._retries:
                    raise
                await asyncio.sleep(self._delay * 2**attempt)
                continue
            if response.status_code not in RETRY_STATUSES or attempt == self._retries:
                return response
            await response.aread()  # let the connection close cleanly before the retry
            await asyncio.sleep(_retry_after(response, self._delay * 2**attempt))
        raise AssertionError("unreachable")

    async def aclose(self) -> None:
        await self._wrapped.aclose()


def _retry_after(response: httpx.Response, default: float) -> float:
    try:
        return min(float(response.headers.get("Retry-After", default)), MAX_RETRY_AFTER)
    except ValueError:
        return default
