"""Historical context for a fingerprint.

Cheap, local, and disproportionately useful. Knowing that a failure has recurred
on eleven separate days changes the conclusion more than any log line will —
and knowing a human already ruled on it changes it completely.
"""

from __future__ import annotations

from ..core.models import Evidence, EvidenceSource, FailureCluster, SourceQuery
from ..store.history import HistoryStore
from .base import CollectionContext, Connector


class HistoryConnector(Connector):
    source = EvidenceSource.HISTORY
    name = "history"
    #: First: a reviewer's prior ruling should be in front of the model before
    #: it starts forming its own opinion.
    order = 5

    def __init__(self, config) -> None:
        super().__init__(config)
        self.settings = config.sources.history
        self._store: HistoryStore | None = None

    def store(self) -> HistoryStore:
        if self._store is None:
            self._store = HistoryStore(self.config.resolve(self.settings.db))
        return self._store

    def available(self) -> tuple[bool, str]:
        if not self.settings.enabled:
            return False, "disabled in config"
        try:
            runs = self.store().recent_runs(limit=1)
        except Exception as exc:  # noqa: BLE001
            return False, f"could not open the history database: {exc}"
        return True, (
            f"{self.config.resolve(self.settings.db)}"
            + (f" (last run {runs[0]['started_at'][:19]})" if runs else " (empty)")
        )

    def collect(
        self,
        query: SourceQuery,
        cluster: FailureCluster,
        context: CollectionContext,
    ) -> list[Evidence]:
        issue = self.store().lookup(cluster.fingerprint)

        # A reviewer's ruling is the strongest evidence the system can hold.
        score = 1.0 if issue.reviewer_verdict else (0.7 if not issue.is_new else 0.4)
        if issue.reviewer_verdict:
            self._log(context, f"reviewer ruling on record: {issue.reviewer_verdict}")
        elif issue.is_flake(self.settings.flake_days_threshold):
            self._log(context, f"seen on {issue.distinct_days} distinct days — flake profile")

        return [
            self._evidence(
                context,
                title=f"History for fingerprint {cluster.fingerprint}",
                content=issue.summary(self.settings.flake_days_threshold),
                score=score,
                is_new=issue.is_new,
                occurrences=issue.total_occurrences,
                distinct_days=issue.distinct_days,
                reviewer_verdict=issue.reviewer_verdict,
            )
        ]
