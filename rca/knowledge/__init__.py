"""Retrieval over product and function specifications.

This is the *only* source in the system that gets vector retrieval, and that is
a deliberate design choice rather than an oversight.

Specs are prose. The words in a failure ("expected settlement to be finalised")
rarely match the words in the clause that governs it ("a split deal reaches
terminal state only after both legs acknowledge"), so lexical search alone
misses the governing rule. Semantic recall genuinely earns its cost here.

Everywhere else the system uses exact addressing instead — a spec file has a
path, a route has a definition, a log has a correlation id — because embedding
an identifier and hoping for a nearest neighbour is strictly worse than looking
it up.
"""

from .chunker import Chunk, chunk_document
from .indexer import SpecIndexer
from .store import HybridStore, SearchHit

__all__ = ["Chunk", "chunk_document", "HybridStore", "SearchHit", "SpecIndexer"]
