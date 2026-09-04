"""Playwright's JSON reporter.

The richest input the system accepts, because Playwright records things a
spreadsheet never captures: the exact failing step, per-attempt retries, the
error's own snippet, and attachments (trace.zip, screenshots, HAR). Generate it
with::

    npx playwright test --reporter=json --output-file=results.json

The loader walks the suite tree, keeps only failed/timedOut results, and mines
each attempt for correlation ids so log queries can be scoped precisely.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..core.errors import IngestError
from ..core.models import ApiCall, FailureRecord
from .base import FailureLoader, LoadedFailures, make_record_id, parse_timestamp

#: Correlation identifiers as they appear in real API responses and log lines.
CORRELATION_PATTERNS = [
    re.compile(r"(?i)\b(?:x-)?(?:correlation|request|trace|transaction)[-_]?id\b\W{0,3}([A-Za-z0-9._:-]{6,64})"),
    re.compile(r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b"),  # UUID
    re.compile(r"\b([0-9a-f]{32})\b"),  # W3C trace-id
]

_URL = re.compile(r"https?://[^\s\"'<>)\]]+")
#: "POST https://…" or "POST /api/cart/checkout" — the verb almost always sits
#: immediately before the URL in Playwright's own error text.
_METHOD_BEFORE_URL = re.compile(
    r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(?=https?://|/)", re.IGNORECASE
)
_STATUS = re.compile(r"(?i)\b(?:status|status[ _]?code|responded with)\W{0,3}(\d{3})\b")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def extract_correlation_ids(text: str, limit: int = 8) -> list[str]:
    """Pull likely correlation ids out of free text, most specific pattern first."""
    found: list[str] = []
    for pattern in CORRELATION_PATTERNS:
        for match in pattern.finditer(text or ""):
            value = match.group(1)
            if value not in found:
                found.append(value)
            if len(found) >= limit:
                return found
    return found


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text or "")


class PlaywrightJSONLoader(FailureLoader):
    name = "playwright-json"
    extensions = (".json",)

    def can_load(self, path: Path) -> bool:
        if path.suffix.lower() != ".json":
            return False
        try:
            head = path.read_text(encoding="utf-8", errors="replace")[:4000]
        except OSError:
            return False
        return '"suites"' in head or '"specs"' in head

    def load(self, path: Path) -> LoadedFailures:
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise IngestError(f"{path.name} is not valid JSON: {exc}") from exc

        result = LoadedFailures(source_path=path, format_name=self.name)
        config = data.get("config") or {}
        root = config.get("rootDir", "")

        for suite in data.get("suites") or []:
            self._walk_suite(suite, [], root, result)

        if not result.records:
            raise IngestError(
                f"{path.name} contains no failing tests.",
                hint="That may be good news — the run was green.",
            )
        return result

    # ------------------------------------------------------------------ #

    def _walk_suite(
        self,
        suite: dict[str, Any],
        ancestry: list[str],
        root: str,
        result: LoadedFailures,
    ) -> None:
        title = suite.get("title") or ""
        path_here = [*ancestry, title] if title else list(ancestry)

        for spec in suite.get("specs") or []:
            self._read_spec(spec, path_here, suite.get("file") or "", root, result)
        for child in suite.get("suites") or []:
            self._walk_suite(child, path_here, root, result)

    def _read_spec(
        self,
        spec: dict[str, Any],
        ancestry: list[str],
        spec_file: str,
        root: str,
        result: LoadedFailures,
    ) -> None:
        if spec.get("ok") is True:
            return

        title = spec.get("title") or ""
        file_path = spec.get("file") or spec_file

        for test in spec.get("tests") or []:
            project = test.get("projectName") or ""
            results = test.get("results") or []
            # Only the final attempt is the real failure; earlier ones are retries.
            final = next(
                (r for r in reversed(results) if r.get("status") in {"failed", "timedOut", "interrupted"}),
                None,
            )
            if final is None:
                continue

            error = final.get("error") or {}
            errors = final.get("errors") or []
            message = strip_ansi(error.get("message") or "")
            if not message and errors:
                message = strip_ansi(errors[0].get("message") or "")
            stack = strip_ansi(error.get("stack") or "")
            if not message and not stack:
                message = f"Test {final.get('status')} with no error message recorded"

            failing_step = self._failing_step(final.get("steps") or [])
            haystack = "\n".join([message, stack, json.dumps(final.get("attachments") or [])])

            result.records.append(
                FailureRecord(
                    id=make_record_id(file_path, title, project, message[:200]),
                    test_title=title,
                    suite=" › ".join(a for a in ancestry if a),
                    spec_file=file_path,
                    project=project,
                    error_message=message,
                    error_type=self._error_type(message, final.get("status") or ""),
                    stack_trace=stack,
                    failing_step=failing_step,
                    started_at=parse_timestamp(final.get("startTime")),
                    duration_ms=final.get("duration"),
                    retry_count=int(final.get("retry") or 0),
                    status=str(final.get("status") or "failed"),
                    api_calls=self._api_calls(haystack),
                    correlation_ids=extract_correlation_ids(haystack),
                    attachments=[
                        a.get("path") or a.get("name") or ""
                        for a in (final.get("attachments") or [])
                    ],
                    raw={"root_dir": root, "annotations": spec.get("annotations") or []},
                )
            )

    def _failing_step(self, steps: list[dict[str, Any]], prefix: str = "") -> str:
        """Deepest step carrying an error — the actual line that blew up."""
        for step in steps:
            label = f"{prefix}{step.get('title') or ''}"
            nested = self._failing_step(step.get("steps") or [], f"{label} › ")
            if nested:
                return nested
            if step.get("error"):
                return label
        return ""

    def _error_type(self, message: str, status: str) -> str:
        if status == "timedOut":
            return "TimeoutError"
        match = re.match(r"\s*([A-Za-z_][\w.]*(?:Error|Exception))\b", message)
        return match.group(1) if match else ""

    def _api_calls(self, text: str) -> list[ApiCall]:
        """Reconstruct the HTTP calls named in the error text.

        The method matters as much as the path: it is half the key used to match
        an operation in the API catalog, and reporting a POST as a GET makes the
        resolved contract wrong even when the route is right.
        """
        from urllib.parse import urlsplit

        calls: list[ApiCall] = []
        seen: set[str] = set()
        status_match = _STATUS.search(text)
        status = int(status_match.group(1)) if status_match else None

        # Map each URL to the verb immediately preceding it, where there is one.
        methods: dict[int, str] = {
            match.end(): match.group(1).upper() for match in _METHOD_BEFORE_URL.finditer(text)
        }

        for match in list(_URL.finditer(text))[:5]:
            url = match.group(0).rstrip(".,;)")
            if url in seen:
                continue
            seen.add(url)
            calls.append(
                ApiCall(
                    method=methods.get(match.start(), "GET"),
                    url=url,
                    path=urlsplit(url).path,
                    status=status,
                )
            )
        return calls
