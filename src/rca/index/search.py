"""Hybrid search over the index: vector similarity and keywords, merged with reciprocal rank fusion (RRF).

Vectors find text with the same meaning; keywords find exact ids such as BR-01 or CLAIM_LIMIT_REACHED.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import asyncpg

from rca.index.embed import Embedder, to_pgvector

_CANDIDATES = 40  # taken from each of the two searches before fusing
_RRF_K = 60

# Keywords use OR between words (plainto_tsquery uses AND), so partial matches still rank.
_KEYWORDS = "replace(plainto_tsquery('english', $2)::text, '&', '|')::tsquery"

_SEARCH = f"""
WITH vector_hits AS (
    SELECT id, row_number() OVER (ORDER BY embedding <=> $1::text::vector) AS rank
    FROM chunks
    WHERE embed_model = $3
    ORDER BY embedding <=> $1::text::vector
    LIMIT {_CANDIDATES}
), keyword_hits AS (
    SELECT id, row_number() OVER (ORDER BY ts_rank_cd(tsv, {_KEYWORDS}) DESC) AS rank
    FROM chunks
    WHERE tsv @@ {_KEYWORDS}
    ORDER BY ts_rank_cd(tsv, {_KEYWORDS}) DESC
    LIMIT {_CANDIDATES}
)
SELECT c.id AS chunk_id, c.heading, c.text, d.source_id, d.external_id, d.title, d.url, d.version, d.indexed_at,
       v.rank AS vector_rank, k.rank AS keyword_rank,
       coalesce(1.0 / ({_RRF_K} + v.rank), 0) + coalesce(1.0 / ({_RRF_K} + k.rank), 0) AS score
FROM (SELECT id FROM vector_hits UNION SELECT id FROM keyword_hits) AS hit
JOIN chunks c ON c.id = hit.id
JOIN documents d ON d.id = c.document_id
LEFT JOIN vector_hits v ON v.id = hit.id
LEFT JOIN keyword_hits k ON k.id = hit.id
WHERE d.active
ORDER BY score DESC
LIMIT $4
"""


@dataclass
class SearchHit:
    chunk_id: int
    source_id: str
    external_id: str
    title: str
    heading: str
    text: str
    url: str
    version: int
    indexed_at: datetime
    score: float
    vector_rank: int | None
    keyword_rank: int | None
    freshness: str = "not checked"  # current, refreshed, removed or unverified after a freshness check
    checked_at: datetime | None = None

    @property
    def body(self) -> str:
        """The chunk text without its breadcrumb line."""
        return self.text.split("\n\n", 1)[-1]


async def search(pool: asyncpg.Pool, embedder: Embedder, query: str, limit: int = 5) -> list[SearchHit]:
    if not query.strip():
        return []
    vector = to_pgvector(await embedder.embed_query(query))
    rows = await pool.fetch(_SEARCH, vector, query, embedder.model, limit)
    return [SearchHit(**{**dict(row), "score": float(row["score"])}) for row in rows]
