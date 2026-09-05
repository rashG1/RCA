"""Loader interface and the field-mapping machinery.

Real error sheets are never in the shape you want. One team's column is
``Error Message``, another's is ``failure_reason``, a third exports
``Details``. Rather than making every client rename their columns, loaders match
headers against an alias table — and any client can extend that table in
``config/rca.yaml`` without touching code.
"""

from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from ..core.models import FailureRecord

#: canonical field -> accepted header spellings (lower-cased, punctuation-free)
#:
#: Ordering is significant: the first alias present in the sheet wins. So the
#: precise names come first and the vague ones last, which is what stops a sheet
#: containing both "Error" and "Comments" binding the error to the comments
#: column. The list is long on purpose — every heading covered here is one a
#: client does not have to configure or rename.
FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "test_title": ("test", "testname", "testtitle", "title", "scenario", "scenarioname",
                   "case", "testcase", "testscenario", "testdescription", "name"),
    "suite": ("suite", "testsuite", "feature", "module", "epic", "describe", "component"),
    "spec_file": ("file", "specfile", "spec", "scriptpath", "script", "testscript",
                  "path", "testfile", "location", "filepath"),
    "project": ("project", "app", "application", "product", "browser", "projectname"),
    "environment": ("env", "environment", "envname", "testenv", "stage", "region", "tenant"),
    "error_message": ("error", "errormessage", "errorlog", "message", "failure",
                      "failurereason", "failuremessage", "reason",
                      "defectdescription", "bugdescription", "defect", "issue",
                      "observedbehaviour", "observedbehavior", "actualresult",
                      "details", "errordetails", "description", "exception",
                      "actual", "comments", "remarks"),
    "error_type": ("errortype", "type", "category", "exceptiontype", "errorclass",
                   "defecttype", "failuretype"),
    "stack_trace": ("stack", "stacktrace", "trace", "traceback", "callstack", "stacklog"),
    "failing_step": ("step", "failingstep", "failedstep", "action", "laststep",
                     "teststep", "stepname"),
    "started_at": ("timestamp", "time", "date", "starttime", "startedat", "executedon",
                   "executiondate", "when", "rundate"),
    "duration_ms": ("duration", "durationms", "elapsed", "timems", "runtime", "executiontime"),
    "retry_count": ("retry", "retries", "retrycount", "attempt", "attempts", "rerun"),
    "status": ("status", "result", "outcome", "state", "teststatus", "executionstatus",
               "passfail", "testresult"),
    "correlation_ids": ("correlationid", "traceid", "requestid", "xrequestid", "spanid",
                        "correlation", "correlationref", "traceref", "transactionid"),
    "api_endpoint": ("endpoint", "api", "url", "route", "apiendpoint", "requesturl",
                     "uri", "apipath", "servicecall"),
    "api_method": ("method", "httpmethod", "verb", "requestmethod"),
    "api_status": ("statuscode", "httpstatus", "responsecode", "responsestatus", "httpcode"),
}

_NORMALISE = re.compile(r"[^a-z0-9]+")


def normalise_header(header: str) -> str:
    return _NORMALISE.sub("", str(header).strip().lower())


def build_field_map(
    headers: Iterable[str],
    extra_aliases: dict[str, list[str]] | None = None,
) -> dict[str, str]:
    """Map canonical field names onto the actual headers present.

    First match wins, so a sheet with both ``Error`` and ``Details`` binds
    ``error_message`` to whichever appears first in the alias list.
    """
    aliases = {k: list(v) for k, v in FIELD_ALIASES.items()}
    for field_name, extra in (extra_aliases or {}).items():
        aliases.setdefault(field_name, []).extend(normalise_header(a) for a in extra)

    normalised = {normalise_header(h): h for h in headers}
    mapping: dict[str, str] = {}
    for canonical, candidates in aliases.items():
        for candidate in candidates:
            if candidate in normalised:
                mapping[canonical] = normalised[candidate]
                break
    return mapping


# --------------------------------------------------------------------------- #

_TIMESTAMP_FORMATS = (
    "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%fZ",
    "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S",
)


def parse_timestamp(value: Any) -> datetime | None:
    if value in (None, "", "nan"):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        # Heuristic: milliseconds since epoch if it is implausibly large.
        seconds = float(value) / 1000 if float(value) > 1e11 else float(value)
        try:
            return datetime.fromtimestamp(seconds)
        except (OSError, OverflowError, ValueError):
            return None
    text = str(value).strip()
    for fmt in _TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(str(value).strip().rstrip("ms").strip())
    except (TypeError, ValueError):
        return None


def parse_int(value: Any, default: int = 0) -> int:
    parsed = parse_float(value)
    return int(parsed) if parsed is not None else default


def make_record_id(*parts: str) -> str:
    digest = hashlib.sha1("|".join(p or "" for p in parts).encode("utf-8", "ignore")).hexdigest()
    return f"F-{digest[:10]}"


# --------------------------------------------------------------------------- #


@dataclass
class LoadedFailures:
    records: list[FailureRecord] = field(default_factory=list)
    source_path: Path | None = None
    format_name: str = ""
    #: Non-fatal problems worth telling the user about: unmapped columns, rows
    #: skipped for having no error text, timestamps that would not parse.
    warnings: list[str] = field(default_factory=list)
    #: Columns present in the source that no canonical field claimed. Surfaced
    #: so a user can see what the importer ignored and add an alias if needed.
    unmapped_columns: list[str] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.records)


class FailureLoader(ABC):
    """Base class for every input format."""

    name: str = "base"
    extensions: tuple[str, ...] = ()

    def __init__(self, extra_aliases: dict[str, list[str]] | None = None) -> None:
        self.extra_aliases = extra_aliases or {}

    @abstractmethod
    def can_load(self, path: Path) -> bool: ...

    @abstractmethod
    def load(self, path: Path) -> LoadedFailures: ...
