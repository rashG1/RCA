"""An in-memory Microsoft Graph, served through httpx.MockTransport: sign-in, workbook reads and $batch."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

GRAPH = "https://graph.microsoft.com/v1.0"


@dataclass
class FakeSheet:
    headers: list[str]
    rows: list[list[str]] = field(default_factory=list)

    def values(self, first_col: int, last_col: int, first_row: int, last_row: int) -> list[list[str]]:
        """The cells in an A1 range, 1-based and inclusive, padded like Excel does."""
        table = [self.headers, *self.rows]
        out: list[list[str]] = []
        for row_number in range(first_row, last_row + 1):
            row = table[row_number - 1] if row_number <= len(table) else []
            out.append([row[col - 1] if col <= len(row) else "" for col in range(first_col, last_col + 1)])
        return out


class FakeGraph:
    """Enough of Graph for the Excel source. Records every request so tests can count round trips."""

    item_id = "01ITEM"
    account = "Rashmika Rathnayaka"

    def __init__(self) -> None:
        self.sheets: dict[str, FakeSheet] = {}
        self.last_modified = datetime(2026, 10, 10, 9, 0, tzinfo=UTC)
        self.requests: list[str] = []  # "GET /path" or "POST /$batch(n)" per round trip
        self.token_forms: list[dict[str, str]] = []  # every form posted to the token endpoint
        self.refresh_fails = False  # the stored sign-in is spent: only a fresh sign-in helps
        self.offline = False
        self.shared_fails = False  # sharedWithMe unavailable, own drive still fine
        self.recent_fails = False  # a just-uploaded file missing from the recent listing

    # --- Setting up a workbook ---

    @classmethod
    def with_two_layouts(cls) -> FakeGraph:
        """5 sheets on one layout, 24 on another — the case the dashboard has to group."""
        fake = cls()
        specs = ["Test ID", "Scenario", "Steps", "Owner", "Last Run"]
        for name in ("Login", "Cart", "Checkout", "Payments", "Orders"):
            fake.sheets[name] = FakeSheet(specs)
        fake.sheets["Login"].rows = [
            ["E2E-AUTH-01", "Sign up and verify", "Open /signup, submit, click the email link", "ana", "pass"],
            ["E2E-AUTH-02", "Unverified member cannot claim", "Sign in unverified, open a freebie", "ana", "fail"],
        ]
        fake.sheets["Cart"].rows = [
            ["E2E-FRB-04", "Daily claim limit", "Claim 3 freebies, then claim a 4th", "bo", "fail"],
        ]
        admin = ["TC_ID", "Description", "Priority", "Tester"]
        for i in range(1, 25):
            fake.sheets[f"Admin_{i:02}"] = FakeSheet(admin)
        fake.sheets["Admin_01"].rows = [["ADM-1", "Moderator hides a listing", "High", "cy"]]
        return fake

    def edit(self, sheet: str, row: int, values: list[str]) -> None:
        """Change a row and move the file's timestamp, as editing in Excel Online would."""
        self.sheets[sheet].rows[row] = values
        self.last_modified = datetime(2026, 10, 10, 10, 30, tzinfo=UTC)

    # --- The API ---

    async def handle(self, request: httpx.Request) -> httpx.Response:
        if self.offline:
            raise httpx.ConnectError("offline", request=request)
        url = str(request.url)

        if "oauth2/v2.0/token" in url:
            return self._token(request)

        path = url.removeprefix(GRAPH).split("?")[0]
        if request.method == "POST" and path == "/$batch":
            body = json.loads(request.content)
            self.requests.append(f"POST /$batch({len(body['requests'])})")
            return _json({"responses": [self._batch_item(sub) for sub in body["requests"]]})

        self.requests.append(f"GET {path}")
        return self._get(path)

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = dict(pair.split("=", 1) for pair in request.content.decode().split("&"))
        self.token_forms.append(form)
        if form.get("grant_type") == "refresh_token" and self.refresh_fails:
            return httpx.Response(400, json={"error_description": "AADSTS70008: refresh token expired"})
        body: dict[str, Any] = {"access_token": "fake-access-token", "expires_in": 3600}
        if form.get("grant_type") == "authorization_code":
            body["refresh_token"] = "fake-refresh-token"
        return _json(body)

    def _batch_item(self, sub: dict[str, Any]) -> dict[str, Any]:
        response = self._get(sub["url"])
        return {"id": sub["id"], "status": response.status_code, "body": response.json()}

    def _get(self, path: str) -> httpx.Response:
        if path == "/me":
            return _json({"displayName": self.account, "userPrincipalName": "bot@example.com"})
        if path == "/me/drive/recent":
            return _json({"value": [] if self.recent_fails else [self._item()]})
        if path == "/me/drive/root/children":
            return _json({"value": [self._item(), {**self._item(), "id": "01DOC", "name": "Notes.docx"}]})
        if path == "/me/drive/sharedWithMe":
            if self.shared_fails:
                return httpx.Response(403)
            return _json({"value": []})
        if path == f"/me/drive/items/{self.item_id}":
            return _json(self._item())
        if path == f"/me/drive/items/{self.item_id}/workbook/worksheets":
            return _json({"value": [{"name": name} for name in self.sheets]})
        match = re.fullmatch(
            rf"/me/drive/items/{self.item_id}/workbook/worksheets/([^/]+)/range\(address='([A-Z]+\d+:[A-Z]+\d+)'\)",
            path,
        )
        if match:
            sheet = self.sheets.get(match.group(1))
            if sheet is None:
                return httpx.Response(404)
            first, last = match.group(2).split(":")
            (fc, fr), (lc, lr) = _cell(first), _cell(last)
            return _json({"address": match.group(2), "values": sheet.values(fc, lc, fr, lr)})
        return httpx.Response(404)

    def _item(self) -> dict[str, Any]:
        return {
            "id": self.item_id,
            "name": "E2E Test Specs.xlsx",
            "webUrl": "https://example-my.sharepoint.com/E2E%20Test%20Specs.xlsx",
            "lastModifiedDateTime": self.last_modified.isoformat().replace("+00:00", "Z"),
        }


def _json(data: object) -> httpx.Response:
    return httpx.Response(200, json=data)


def _cell(address: str) -> tuple[int, int]:
    """ "B7" -> (2, 7)."""
    letters = "".join(c for c in address if c.isalpha())
    column = 0
    for letter in letters:
        column = column * 26 + (ord(letter) - ord("A") + 1)
    return column, int("".join(c for c in address if c.isdigit()))
