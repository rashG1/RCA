"""Run history — the system's memory, and its learning loop.

Every investigated fingerprint is recorded with its verdict and, when a reviewer
gives one, their correction. That turns a stateless analyser into something that
gets better with use:

* **Flake detection.** A fingerprint that has appeared on many separate days and
  passes on retry is a flake, and saying so up front is worth more than another
  paragraph of speculation about it.
* **Regression vs. recurrence.** "First seen today" and "seen 40 times since
  March" call for completely different responses from a reader.
* **Reviewer feedback.** A human verdict on a fingerprint outranks the model's
  own conclusion for every future occurrence — the system defers to it and says
  so, which is what earns a team's trust over months rather than minutes.

SQLite: one file, no server, easy to commit to a repo or ship to a client.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.models import FailureCluster, Verdict

_SCHEMA = """
CREATE TABLE IF NOT EXISTS occurrences (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint   TEXT NOT NULL,
    run_id        TEXT NOT NULL,
    seen_at       TEXT NOT NULL,
    seen_day      TEXT NOT NULL,
    count         INTEGER NOT NULL DEFAULT 1,
    signature     TEXT NOT NULL DEFAULT '',
    category      TEXT NOT NULL DEFAULT '',
    environment   TEXT NOT NULL DEFAULT '',
    spec_files    TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_occ_fingerprint ON occurrences(fingerprint);

CREATE TABLE IF NOT EXISTS verdicts (
    fingerprint   TEXT NOT NULL,
    run_id        TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    headline      TEXT NOT NULL DEFAULT '',
    fault_domain  TEXT NOT NULL DEFAULT '',
    confidence    REAL NOT NULL DEFAULT 0,
    payload       TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (fingerprint, run_id)
);

CREATE TABLE IF NOT EXISTS feedback (
    fingerprint     TEXT PRIMARY KEY,
    verdict         TEXT NOT NULL,
    fault_domain    TEXT NOT NULL DEFAULT '',
    note            TEXT NOT NULL DEFAULT '',
    reviewer        TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id        TEXT PRIMARY KEY,
    started_at    TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT '',
    records       INTEGER NOT NULL DEFAULT 0,
    clusters      INTEGER NOT NULL DEFAULT 0,
    provider      TEXT NOT NULL DEFAULT '',
    model         TEXT NOT NULL DEFAULT '',
    cost_usd      REAL NOT NULL DEFAULT 0
);
"""


@dataclass
class KnownIssue:
    """What history knows about one fingerprint."""

    fingerprint: str
    total_occurrences: int = 0
    distinct_days: int = 0
    first_seen: str = ""
    last_seen: str = ""
    previous_headline: str = ""
    previous_fault_domain: str = ""
    previous_confidence: float = 0.0
    reviewer_verdict: str = ""
    reviewer_fault_domain: str = ""
    reviewer_note: str = ""
    reviewer: str = ""

    @property
    def is_new(self) -> bool:
        return self.total_occurrences == 0

    def is_flake(self, day_threshold: int) -> bool:
        return self.distinct_days >= day_threshold

    def summary(self, day_threshold: int = 3) -> str:
        if self.is_new:
            return "First occurrence — this fingerprint has never been seen before."

        lines = [
            f"Seen {self.total_occurrences} time(s) across {self.distinct_days} distinct day(s); "
            f"first {self.first_seen}, most recently {self.last_seen}."
        ]
        if self.is_flake(day_threshold):
            lines.append(
                "Recurring across many days without being fixed — this fingerprint "
                "has the profile of a known flake rather than a fresh regression."
            )
        if self.reviewer_verdict:
            lines.append(
                f"A human reviewer previously ruled this '{self.reviewer_verdict}'"
                + (f" ({self.reviewer_fault_domain})" if self.reviewer_fault_domain else "")
                + (f": {self.reviewer_note}" if self.reviewer_note else "")
                + ". A reviewer's ruling outranks any automated conclusion."
            )
        elif self.previous_headline:
            lines.append(
                f"Last automated verdict: {self.previous_headline} "
                f"({self.previous_fault_domain}, confidence {self.previous_confidence:.0%})."
            )
        return "\n".join(lines)


class HistoryStore:
    def __init__(self, db_path: str | Path) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # -- writes ---------------------------------------------------------- #

    def record_run(self, run_id: str, **fields: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO runs "
                "(run_id, started_at, source, records, clusters, provider, model, cost_usd) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    fields.get("started_at") or datetime.now(timezone.utc).isoformat(),
                    str(fields.get("source", "")),
                    int(fields.get("records", 0)),
                    int(fields.get("clusters", 0)),
                    str(fields.get("provider", "")),
                    str(fields.get("model", "")),
                    float(fields.get("cost_usd", 0.0)),
                ),
            )

    def record_cluster(self, run_id: str, cluster: FailureCluster) -> None:
        now = datetime.now(timezone.utc)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO occurrences "
                "(fingerprint, run_id, seen_at, seen_day, count, signature, category, "
                " environment, spec_files) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    cluster.fingerprint,
                    run_id,
                    now.isoformat(),
                    now.date().isoformat(),
                    cluster.count,
                    cluster.signature[:500],
                    cluster.category,
                    cluster.representative.environment,
                    json.dumps(cluster.affected_specs[:20]),
                ),
            )

    def record_verdict(self, run_id: str, verdict: Verdict) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO verdicts "
                "(fingerprint, run_id, created_at, headline, fault_domain, confidence, payload) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    verdict.cluster_fingerprint,
                    run_id,
                    datetime.now(timezone.utc).isoformat(),
                    verdict.headline[:500],
                    verdict.fault_domain.value,
                    verdict.confidence,
                    verdict.model_dump_json(),
                ),
            )

    def record_feedback(
        self,
        fingerprint: str,
        verdict: str,
        *,
        fault_domain: str = "",
        note: str = "",
        reviewer: str = "",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO feedback "
                "(fingerprint, verdict, fault_domain, note, reviewer, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    fingerprint,
                    verdict,
                    fault_domain,
                    note,
                    reviewer,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    # -- reads ----------------------------------------------------------- #

    def lookup(self, fingerprint: str) -> KnownIssue:
        issue = KnownIssue(fingerprint=fingerprint)
        with self._connect() as conn:
            stats = conn.execute(
                "SELECT COUNT(*) AS runs, COALESCE(SUM(count), 0) AS total, "
                "COUNT(DISTINCT seen_day) AS days, MIN(seen_at) AS first, MAX(seen_at) AS last "
                "FROM occurrences WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()
            if stats and stats["runs"]:
                issue.total_occurrences = int(stats["total"] or 0)
                issue.distinct_days = int(stats["days"] or 0)
                issue.first_seen = str(stats["first"] or "")[:19]
                issue.last_seen = str(stats["last"] or "")[:19]

            previous = conn.execute(
                "SELECT headline, fault_domain, confidence FROM verdicts "
                "WHERE fingerprint = ? ORDER BY created_at DESC LIMIT 1",
                (fingerprint,),
            ).fetchone()
            if previous:
                issue.previous_headline = str(previous["headline"])
                issue.previous_fault_domain = str(previous["fault_domain"])
                issue.previous_confidence = float(previous["confidence"] or 0)

            review = conn.execute(
                "SELECT verdict, fault_domain, note, reviewer FROM feedback WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()
            if review:
                issue.reviewer_verdict = str(review["verdict"])
                issue.reviewer_fault_domain = str(review["fault_domain"])
                issue.reviewer_note = str(review["note"])
                issue.reviewer = str(review["reviewer"])
        return issue

    def recent_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def top_offenders(self, limit: int = 10) -> list[dict[str, Any]]:
        """Fingerprints that cost the most test failures over time."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT fingerprint, SUM(count) AS total, COUNT(DISTINCT seen_day) AS days, "
                "MAX(signature) AS signature, MAX(category) AS category "
                "FROM occurrences GROUP BY fingerprint ORDER BY total DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
