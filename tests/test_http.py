"""RetryTransport: the retry policy shared by every outbound client (Confluence, Ollama, ...)."""

from __future__ import annotations

import httpx
import pytest

from rca.http import RetryTransport

REQUEST = httpx.Request("GET", "https://example.com/thing")


def responses(*items: int | type[httpx.TransportError]) -> httpx.MockTransport:
    """A transport that returns/raises the next item on each call, repeating the last one after that."""
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        status = items[min(calls, len(items) - 1)]
        calls += 1
        if isinstance(status, type):
            raise status("boom", request=request)
        return httpx.Response(status)

    return httpx.MockTransport(handle)


async def test_succeeds_without_retrying_when_the_first_try_works() -> None:
    wrapped = responses(200)
    transport = RetryTransport(wrapped, delay=0)
    response = await transport.handle_async_request(REQUEST)
    assert response.status_code == 200


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_retries_each_retryable_status_then_returns_the_eventual_success(status: int) -> None:
    transport = RetryTransport(responses(status, status, 200), retries=3, delay=0)
    response = await transport.handle_async_request(REQUEST)
    assert response.status_code == 200


async def test_gives_up_after_the_configured_number_of_retries() -> None:
    transport = RetryTransport(responses(503), retries=2, delay=0)
    response = await transport.handle_async_request(REQUEST)
    assert response.status_code == 503  # the last response is returned, not raised


async def test_retries_a_connection_error_then_returns_the_eventual_success() -> None:
    transport = RetryTransport(responses(httpx.ConnectError, 200), retries=3, delay=0)
    response = await transport.handle_async_request(REQUEST)
    assert response.status_code == 200


async def test_raises_the_connection_error_once_retries_are_exhausted() -> None:
    transport = RetryTransport(responses(httpx.ConnectError), retries=2, delay=0)
    with pytest.raises(httpx.ConnectError):
        await transport.handle_async_request(REQUEST)


async def test_a_client_error_is_not_retried() -> None:
    wrapped = responses(404, 200)  # if 404 were retried, this would return 200
    transport = RetryTransport(wrapped, retries=3, delay=0)
    response = await transport.handle_async_request(REQUEST)
    assert response.status_code == 404


def mock_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Replace asyncio.sleep with one that records the delay instead of waiting, so tests run instantly."""
    waited: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr("rca.http.asyncio.sleep", fake_sleep)
    return waited


async def retry_after(header_value: str) -> None:
    """Make a 429 carrying this Retry-After header, followed by a success, so mock_sleep records the delay."""
    calls = 0

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": header_value}) if calls == 1 else httpx.Response(200)

    transport = RetryTransport(httpx.MockTransport(handle), delay=1)
    await transport.handle_async_request(REQUEST)


async def test_waits_the_time_a_server_asks_for(monkeypatch: pytest.MonkeyPatch) -> None:
    waited = mock_sleep(monkeypatch)
    await retry_after("5")
    assert waited == [5.0]


async def test_a_retry_after_longer_than_the_cap_is_shortened(monkeypatch: pytest.MonkeyPatch) -> None:
    waited = mock_sleep(monkeypatch)
    await retry_after("9999")
    assert waited == [30.0]
