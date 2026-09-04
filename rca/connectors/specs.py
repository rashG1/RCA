"""Product and function specifications, retrieved semantically.

The only RAG source in the system. Its job is to answer a question no log or
stack trace can: *what was this supposed to do?* Without that, an analysis can
tell you the response was a 500 but never whether a 409 would have been correct
— and that distinction is the difference between "the service is broken" and
"the test's expectation is wrong".

Retrieval is hybrid (see :mod:`rca.knowledge.store`), and every returned chunk
carries its document path and heading trail so a reviewer can open the exact
clause the conclusion rests on.
"""

from __future__ import annotations

from ..core.models import Evidence, EvidenceSource, FailureCluster, SourceQuery
from ..knowledge.indexer import SpecIndexer
from ..knowledge.store import HybridStore
from .base import CollectionContext, Connector


class SpecConnector(Connector):
    source = EvidenceSource.SPEC
    name = "product-specs"
    order = 20

    def __init__(self, config) -> None:
        super().__init__(config)
        self.settings = config.sources.product_specs
        self._store: HybridStore | None = None

    def store(self, bus=None) -> HybridStore:
        if self._store is None:
            indexer = SpecIndexer(self.config, bus)
            store = indexer.store()
            # An index that was never built is the single most common setup
            # mistake, so build it on demand rather than failing.
            self._store = store.load() if store.exists else indexer.build()
        return self._store

    def available(self) -> tuple[bool, str]:
        if not self.settings.enabled:
            return False, "disabled in config"

        indexer = SpecIndexer(self.config)
        store = indexer.store()
        if store.exists:
            return True, store.load().describe()

        # No index yet. That is the normal state on a first run, and it is not a
        # reason to skip the source: collect() builds the index on demand. What
        # would make it genuinely unavailable is having no documents to index —
        # so that, and only that, is what gets reported as unavailable.
        documents = indexer.discover()
        if not documents:
            paths = ", ".join(self.settings.paths) or "(none configured)"
            return False, f"no specification documents found under {paths}"
        return True, f"{len(documents)} document(s) found; index builds on first use"

    def collect(
        self,
        query: SourceQuery,
        cluster: FailureCluster,
        context: CollectionContext,
    ) -> list[Evidence]:
        store = self.store(context.bus)
        if not store.chunks:
            self._warn(context, "the specification index is empty")
            return []

        text = query.query or cluster.signature
        hits = store.search(text, top_k=self.settings.top_k)
        if not hits:
            self._warn(context, f"no specification matched '{text[:60]}'")
            return []

        if not store.semantic_enabled:
            self._warn(
                context,
                "retrieval is keyword-only; install 'rca-copilot[rag]' for semantic recall",
            )

        self._log(context, f"{len(hits)} spec passage(s) for '{text[:50]}'")
        return [
            self._evidence(
                context,
                title=f"Spec: {hit.chunk.title}",
                content=hit.chunk.text,
                uri=hit.chunk.source_path,
                score=hit.score,
                matched_by=", ".join(hit.matched_by),
                heading=hit.chunk.heading_path,
            )
            for hit in hits
        ]
