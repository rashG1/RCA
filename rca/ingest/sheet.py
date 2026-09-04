"""Error sheets: CSV, TSV and Excel.

This is the format most QA teams actually hand over — a spreadsheet someone
maintains after each regression run. It is also the messiest, so this loader is
the forgiving one: it sniffs the delimiter, tolerates arbitrary column names via
the alias table, splits multi-value cells, and tells you which columns it could
not place instead of silently dropping them.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any, Iterator

from ..core.errors import IngestError
from ..core.models import ApiCall, FailureRecord
from .base import (
    FailureLoader,
    LoadedFailures,
    build_field_map,
    make_record_id,
    parse_float,
    parse_int,
    parse_timestamp,
)

_SPLIT = re.compile(r"[,\s;|]+")
_PASSED = {"pass", "passed", "ok", "success", "succeeded", "green"}
_SKIPPED = {"skip", "skipped", "pending", "todo", "disabled"}


def _clean(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"nan", "none", "null", "n/a", "-"} else text


class SheetLoader(FailureLoader):
    name = "sheet"
    extensions = (".csv", ".tsv", ".xlsx", ".xlsm", ".ods")

    def can_load(self, path: Path) -> bool:
        return path.suffix.lower() in self.extensions

    # ------------------------------------------------------------------ #

    def load(self, path: Path) -> LoadedFailures:
        rows = list(self._read(path))
        if not rows:
            raise IngestError(f"{path.name} has no data rows.")

        headers = list(rows[0].keys())
        field_map = build_field_map(headers, self.extra_aliases)
        if "error_message" not in field_map:
            raise IngestError(
                f"{path.name} has no column that looks like an error message. "
                f"Columns found: {', '.join(headers)}",
                hint="Add an alias under ingest.extra_aliases.error_message in config/rca.yaml.",
            )

        result = LoadedFailures(source_path=path, format_name=self.name)
        result.unmapped_columns = [h for h in headers if h not in set(field_map.values())]

        for index, row in enumerate(rows, start=2):  # row 1 is the header
            record = self._to_record(row, field_map, path, index, result)
            if record is not None:
                result.records.append(record)

        if not result.records:
            raise IngestError(
                f"{path.name} parsed cleanly but contained no failing rows.",
                hint="Rows whose status is passed/skipped are ignored by design.",
            )
        return result

    # ------------------------------------------------------------------ #

    def _read(self, path: Path) -> Iterator[dict[str, Any]]:
        suffix = path.suffix.lower()
        if suffix in {".csv", ".tsv"}:
            yield from self._read_delimited(path)
        else:
            yield from self._read_excel(path)

    def _read_delimited(self, path: Path) -> Iterator[dict[str, Any]]:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        sample = raw[:8192]
        try:
            dialect: Any = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel_tab if path.suffix.lower() == ".tsv" else csv.excel
        reader = csv.DictReader(raw.splitlines(), dialect=dialect)
        for row in reader:
            yield {(k or "").strip(): v for k, v in row.items() if k is not None}

    def _read_excel(self, path: Path) -> Iterator[dict[str, Any]]:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise IngestError(
                f"Reading {path.suffix} files needs openpyxl.",
                hint="pip install 'rca-copilot[sheets]'  (or export the sheet as CSV)",
            ) from exc

        workbook = load_workbook(path, read_only=True, data_only=True)
        sheet = workbook.active
        rows = sheet.iter_rows(values_only=True)
        try:
            header = next(rows)
        except StopIteration:
            return
        names = [_clean(h) or f"column_{i}" for i, h in enumerate(header)]
        for values in rows:
            if all(v in (None, "") for v in values):
                continue
            yield dict(zip(names, values))
        workbook.close()

    # ------------------------------------------------------------------ #

    def _to_record(
        self,
        row: dict[str, Any],
        field_map: dict[str, str],
        path: Path,
        line: int,
        result: LoadedFailures,
    ) -> FailureRecord | None:
        def get(field: str) -> str:
            column = field_map.get(field)
            return _clean(row.get(column)) if column else ""

        status = get("status").lower()
        if status in _PASSED:
            return None
        if status in _SKIPPED:
            return None

        message = get("error_message")
        if not message:
            result.warnings.append(f"row {line}: no error text, skipped")
            return None

        started_at = parse_timestamp(row.get(field_map.get("started_at", ""), None))
        if field_map.get("started_at") and started_at is None:
            result.warnings.append(f"row {line}: unrecognised timestamp, log window will be widened")

        correlation_ids = [
            token for token in _SPLIT.split(get("correlation_ids")) if len(token) >= 6
        ]

        api_calls: list[ApiCall] = []
        endpoint = get("api_endpoint")
        if endpoint:
            api_calls.append(
                ApiCall(
                    method=(get("api_method") or "GET").upper(),
                    url=endpoint,
                    path=endpoint,
                    status=parse_int(get("api_status")) or None,
                    correlation_id=correlation_ids[0] if correlation_ids else None,
                    timestamp=started_at,
                )
            )

        title = get("test_title") or f"{path.stem} row {line}"
        spec = get("spec_file")

        return FailureRecord(
            id=make_record_id(spec, title, message[:200], str(line)),
            test_title=title,
            suite=get("suite"),
            spec_file=spec,
            project=get("project"),
            environment=get("environment"),
            error_message=message,
            error_type=get("error_type"),
            stack_trace=get("stack_trace"),
            failing_step=get("failing_step"),
            started_at=started_at,
            duration_ms=parse_float(get("duration_ms")),
            retry_count=parse_int(get("retry_count")),
            status=status or "failed",
            api_calls=api_calls,
            correlation_ids=correlation_ids,
            raw={k: _clean(v) for k, v in row.items() if _clean(v)},
        )
