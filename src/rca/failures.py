"""Gather the evidence for a failing test: its spec row from Excel, and the product spec from the index.

This is the deterministic half of an investigation — no LLM. Paste a failure, get back what a human (or later, the
analyst agent) needs to read: the test's own specification, and the product rules it depends on.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from rca.config import LinkPatterns
from rca.index.search import SearchHit
from rca.runtime import Runtime
from rca.sources.excel import GraphError, SpecRow

# Lines that say nothing about the failure but crowd out the words that do.
_NOISE = re.compile(
    r"^\s*(at\s+\S+|.*node_modules.*|\s*\d+\s*\||[-=]{3,}|Error: expect\(received\)\.|Call log:.*)$",
    re.MULTILINE,
)
_WHITESPACE = re.compile(r"\s+")
MAX_QUERY_CHARS = 400  # a search query beyond this adds noise, not recall


@dataclass
class FailureEvidence:
    test_ids: list[str]  # ids found in the pasted text, in the order they appear
    ids_by_kind: dict[str, list[str]]  # every id kind the patterns matched: test_case, requirement, rule, jira
    query: str  # what was searched for, so the result can be judged
    spec_rows: list[SpecRow] = field(default_factory=list)  # from Excel, by test id
    hits: list[SearchHit] = field(default_factory=list)  # from the indexed product docs
    notes: list[str] = field(default_factory=list)  # why a source contributed nothing, if it didn't
    gathered_at: datetime | None = None


def find_ids(text: str, patterns: LinkPatterns) -> dict[str, list[str]]:
    """Every configured id kind found in the text, de-duplicated, in the order they appear.

    Kinds are tried most specific first, and an id already claimed isn't reported again under a looser kind —
    so "BR-01" is a rule, not a Jira key that happens to match the same shape.
    """
    found: dict[str, list[str]] = {}
    claimed: set[str] = set()
    for kind, pattern in patterns.model_dump().items():
        matches = [m for m in dict.fromkeys(re.findall(pattern, text)) if m not in claimed]
        if matches:
            found[kind] = matches
            claimed.update(matches)
    return found


def search_query(text: str, ids: dict[str, list[str]]) -> str:
    """A search query from the failure: its ids first, then the error text with stack noise stripped."""
    words = _WHITESPACE.sub(" ", _NOISE.sub("", text)).strip()
    leading = " ".join(id_value for kind in ("test_case", "requirement", "rule") for id_value in ids.get(kind, []))
    query = f"{leading} {words}".strip()
    return query[:MAX_QUERY_CHARS]


async def gather(runtime: Runtime, text: str, *, limit: int = 5) -> FailureEvidence:
    """Read the test's spec rows and the matching product docs at the same time."""
    patterns = runtime.settings.links
    ids = find_ids(text, patterns)
    test_ids = ids.get("test_case", [])
    query = search_query(text, ids)
    evidence = FailureEvidence(test_ids=test_ids, ids_by_kind=ids, query=query)

    spec_rows, hits = await asyncio.gather(
        _spec_rows(runtime, test_ids, evidence),
        _hits(runtime, query, limit, evidence),
    )
    evidence.spec_rows, evidence.hits = spec_rows, hits
    evidence.gathered_at = datetime.now(UTC)
    if not test_ids:
        evidence.notes.append(
            "No test id was recognised in the text, so no Excel row could be looked up. "
            f"Expected something matching {patterns.test_case!r} — adjust `links:` in rca.yaml if yours differ."
        )
    return evidence


async def _spec_rows(runtime: Runtime, test_ids: list[str], evidence: FailureEvidence) -> list[SpecRow]:
    if not test_ids or not runtime.excel:
        return []
    rows: list[SpecRow] = []
    for source_id, source in runtime.excel.items():
        try:
            rows += await source.lookup(test_ids)
        except GraphError as failure:
            evidence.notes.append(f"{source_id}: {failure}")
    missing = [test_id for test_id in test_ids if test_id not in {row.test_id for row in rows}]
    if missing and not evidence.notes:
        evidence.notes.append(f"No spreadsheet row for {', '.join(missing)}.")
    return rows


async def _hits(runtime: Runtime, query: str, limit: int, evidence: FailureEvidence) -> list[SearchHit]:
    if not query:
        return []
    try:
        return await runtime.search(query, limit=limit)
    except Exception as failure:  # an embedding or database problem shouldn't lose the Excel half
        evidence.notes.append(f"Product docs couldn't be searched: {failure}")
        return []
