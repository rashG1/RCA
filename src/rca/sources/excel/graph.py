"""Microsoft Graph client: delegated sign-in, then read-only workbook calls.

Auth is delegated (the user signs in once in the dashboard) because a personal Microsoft account can't use the
client-credentials grant for its own OneDrive. The refresh token lives in Postgres; access tokens are cached in
memory until they expire.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import asyncpg
import httpx

from rca.config import ExcelSourceConfig

BATCH_LIMIT = 20  # Graph allows 20 sub-requests per $batch call
_TOKEN_SKEW = timedelta(seconds=60)  # refresh a little early, so a call never uses a token that expires mid-flight


class GraphError(Exception):
    """A Graph call failed. `reconnect` means the user must sign in again; retrying won't help."""

    def __init__(self, message: str, *, reconnect: bool = False) -> None:
        super().__init__(message)
        self.reconnect = reconnect


@dataclass(frozen=True)
class DriveItem:
    item_id: str
    name: str
    web_url: str
    last_modified: datetime | None


class Graph:
    def __init__(
        self,
        config: ExcelSourceConfig,
        pool: asyncpg.Pool,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """`transport` is for tests. In production `rca.runtime.open_runtime` passes a `RetryTransport`."""
        self.source_id = config.id
        self._config = config
        self._api = config.api
        self._pool = pool
        self._http = httpx.AsyncClient(timeout=60, transport=transport)
        self._token: str | None = None
        self._token_expires = datetime.min.replace(tzinfo=UTC)

    async def aclose(self) -> None:
        await self._http.aclose()

    # --- Sign-in, driven by the dashboard ---

    def authorize_url(self, state: str) -> tuple[str, str]:
        """The Microsoft sign-in URL, and the PKCE verifier to pass back to `connect` after the redirect."""
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = urlencode(
            {
                "client_id": self._config.client_id,
                "response_type": "code",
                "redirect_uri": self._config.redirect_uri,
                "response_mode": "query",
                "scope": " ".join(self._config.scopes),
                "state": state,
                # PKCE. A public client has no secret to prove itself with, so it proves it started this sign-in
                # by sending the verifier behind this hash when it redeems the code.
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{self._api.authorize.format(tenant=self._config.tenant)}?{query}", verifier

    async def connect(self, code: str, verifier: str) -> str:
        """Swap the sign-in code for a refresh token, store it, and return the account's display name."""
        tokens = await self._post_token({"grant_type": "authorization_code", "code": code, "code_verifier": verifier})
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            raise GraphError("Microsoft didn't return a refresh token. Is the 'offline_access' scope granted?")
        self._use_token(tokens)
        me = await self.get(self._api.me)
        label = next(
            (
                str(me.get(field) or "").strip()
                for field in ("displayName", "userPrincipalName", "mail")
                if str(me.get(field) or "").strip()
            ),
            "Microsoft account",
        )
        await self._pool.execute(
            "INSERT INTO ms_credentials (source_id, refresh_token, account_label) VALUES ($1, $2, $3) "
            "ON CONFLICT (source_id) DO UPDATE SET refresh_token = EXCLUDED.refresh_token, "
            "account_label = EXCLUDED.account_label, connected_at = now()",
            self.source_id,
            refresh_token,
            label,
        )
        return label

    def forget_token(self) -> None:
        """Drop the cached access token, so the next call refreshes. Used by tests and after a failed call."""
        self._token = None

    async def account(self) -> str | None:
        """The connected account's name, or None if nobody has signed in yet."""
        return await self._pool.fetchval(
            "SELECT account_label FROM ms_credentials WHERE source_id = $1", self.source_id
        )

    # --- Reading ---

    async def get(self, path: str, **params: Any) -> dict[str, Any]:
        response = await self._request("GET", path.format(**params))
        return response

    async def batch(self, paths: list[str]) -> list[dict[str, Any]]:
        """Run many GETs in as few round trips as Graph allows. Results come back in the order given."""
        results: list[dict[str, Any]] = []
        for start in range(0, len(paths), BATCH_LIMIT):
            chunk = paths[start : start + BATCH_LIMIT]
            body = {
                "requests": [{"id": str(i), "method": "GET", "url": path} for i, path in enumerate(chunk)],
            }
            response = await self._request("POST", self._api.batch, json=body)
            by_id = {item["id"]: item for item in response.get("responses", [])}
            for i, path in enumerate(chunk):
                item = by_id.get(str(i))
                if item is None or item.get("status", 500) >= 400:
                    status = (item or {}).get("status", "no response")
                    raise GraphError(f"Graph returned {status} for {path}")
                results.append(item.get("body") or {})
        return results

    async def search_workbooks(self, query: str = "") -> list[DriveItem]:
        """Excel files the user can reach, newest first, optionally filtered by name.

        Three listings at once rather than Graph's search: `search` runs off an index that lags behind a fresh
        upload, so a file saved minutes ago can be missing from it. Recent covers files in any folder, children
        covers the drive's root, and sharedWithMe covers files other people own.
        """
        results = await asyncio.gather(
            self.get(self._api.recent),
            self.get(self._api.root_children),
            self.get(self._api.shared_with_me),
            return_exceptions=True,
        )
        items: dict[str, DriveItem] = {}
        for result in results:
            if isinstance(result, BaseException):
                continue  # one listing being unavailable shouldn't hide the others
            for raw in result.get("value", []):
                item = _drive_item(raw)
                if item.name.lower().endswith((".xlsx", ".xlsm")) and query.lower() in item.name.lower():
                    items.setdefault(item.item_id, item)
        if not items and all(isinstance(result, BaseException) for result in results):
            raise next(result for result in results if isinstance(result, BaseException))
        return sorted(items.values(), key=lambda item: (item.last_modified is None, item.last_modified), reverse=True)

    async def item(self, item_id: str) -> DriveItem:
        return _drive_item(await self.get(self._api.item, item_id=item_id))

    # --- Plumbing ---

    async def _request(self, method: str, path: str, json: Any = None) -> dict[str, Any]:
        url = path if path.startswith("http") else self._api.base + path
        headers = {"Authorization": f"Bearer {await self._access_token()}"}
        try:
            response = await self._http.request(method, url, json=json, headers=headers)
        except httpx.TransportError as error:
            raise GraphError(f"Microsoft Graph is unreachable: {error}") from error
        if response.status_code == 401:
            raise GraphError("Microsoft rejected the stored sign-in. Connect the account again.", reconnect=True)
        if response.status_code == 404:
            raise GraphError(f"Graph returned 404 for {path}. If Microsoft changed its API, update `api:` in rca.yaml.")
        if response.is_error:
            raise GraphError(f"Graph returned HTTP {response.status_code}: {response.text[:200]}")
        return response.json()

    async def _access_token(self) -> str:
        if self._token and datetime.now(UTC) < self._token_expires:
            return self._token
        refresh_token = await self._pool.fetchval(
            "SELECT refresh_token FROM ms_credentials WHERE source_id = $1", self.source_id
        )
        if not refresh_token:
            raise GraphError("No Microsoft account is connected yet.", reconnect=True)
        tokens = await self._post_token({"grant_type": "refresh_token", "refresh_token": refresh_token})
        self._use_token(tokens)
        if tokens.get("refresh_token") and tokens["refresh_token"] != refresh_token:
            await self._pool.execute(
                "UPDATE ms_credentials SET refresh_token = $2 WHERE source_id = $1",
                self.source_id,
                tokens["refresh_token"],
            )
        return self._token or ""

    async def _post_token(self, grant: dict[str, str]) -> dict[str, Any]:
        form = {
            "client_id": self._config.client_id,
            "redirect_uri": self._config.redirect_uri,
            "scope": " ".join(self._config.scopes),
            **grant,
        }
        # A confidential client (Web platform) proves itself with a secret; a public client (Mobile and desktop
        # platform, the only one that allows an http loopback redirect) proves itself with PKCE instead.
        if self._config.client_secret is not None:
            form["client_secret"] = self._config.client_secret.get_secret_value()
        url = self._api.token.format(tenant=self._config.tenant)
        try:
            response = await self._http.post(url, data=form)
        except httpx.TransportError as error:
            raise GraphError(f"Microsoft's sign-in service is unreachable: {error}") from error
        if response.is_error:
            detail = response.json().get("error_description", response.text[:200]) if response.content else ""
            # A rejected refresh means the stored token is spent or revoked; only a fresh sign-in fixes it.
            expired = grant["grant_type"] == "refresh_token"
            hint = " Connect the account again." if expired else ""
            raise GraphError(f"Microsoft sign-in failed: {detail}.{hint}", reconnect=expired)
        return response.json()

    def _use_token(self, tokens: dict[str, Any]) -> None:
        self._token = tokens["access_token"]
        self._token_expires = datetime.now(UTC) + timedelta(seconds=int(tokens.get("expires_in", 3600))) - _TOKEN_SKEW


def _drive_item(raw: dict[str, Any]) -> DriveItem:
    modified = raw.get("lastModifiedDateTime")
    return DriveItem(
        item_id=raw["id"],
        name=raw.get("name", ""),
        web_url=raw.get("webUrl", ""),
        last_modified=datetime.fromisoformat(modified) if modified else None,
    )
