"""Write one document into the index: chunk it, embed only new text, and swap it in atomically."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import asyncpg

from rca.connectors.base import SourceDocument
from rca.index.chunking import chunk_markdown
from rca.index.embed import Embedder, to_pgvector

_UPSERT_DOCUMENT = """
INSERT INTO documents (source_id, external_id, title, url, path, labels, version, source_updated_at, content_hash)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
ON CONFLICT (source_id, external_id) DO UPDATE SET
    title = EXCLUDED.title, url = EXCLUDED.url, path = EXCLUDED.path, labels = EXCLUDED.labels,
    version = EXCLUDED.version, source_updated_at = EXCLUDED.source_updated_at, content_hash = EXCLUDED.content_hash,
    active = true, inactive_reason = NULL, indexed_at = now()
RETURNING id
"""

_UPSERT_VERSION = """
INSERT INTO document_versions (document_id, version, title, markdown, content_hash, source_updated_at)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT (document_id, version) DO UPDATE SET
    title = EXCLUDED.title, markdown = EXCLUDED.markdown, content_hash = EXCLUDED.content_hash, indexed_at = now()
"""

_INSERT_CHUNK = """
INSERT INTO chunks (document_id, ordinal, heading, text, content_hash, tokens, embed_model, embedding)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8::text::vector)
"""


@dataclass(frozen=True)
class IndexResult:
    chunks: int
    embedded: int  # distinct chunk texts sent to the embedding model
    reused: int  # chunks whose embedding was already in the index


async def index_document(pool: asyncpg.Pool, embedder: Embedder, source_id: str, doc: SourceDocument) -> IndexResult:
    """Make `doc` the active version. Embedding happens first, so if it fails the old version stays untouched."""
    chunks = chunk_markdown(doc.markdown, doc.title, doc.path)
    rows = await pool.fetch(
        "SELECT DISTINCT ON (content_hash) content_hash, embedding::text AS embedding FROM chunks "
        "WHERE embed_model = $1 AND content_hash = ANY($2::text[])",
        embedder.model,
        list({chunk.content_hash for chunk in chunks}),
    )
    vectors: dict[str, str] = {row["content_hash"]: row["embedding"] for row in rows}
    new_texts = {chunk.content_hash: chunk.text for chunk in chunks if chunk.content_hash not in vectors}
    if new_texts:
        embedded = await embedder.embed_documents(list(new_texts.values()))
        vectors.update(zip(new_texts, map(to_pgvector, embedded), strict=True))

    async with pool.acquire() as conn, conn.transaction():
        document_id = await conn.fetchval(
            _UPSERT_DOCUMENT,
            source_id,
            doc.external_id,
            doc.title,
            doc.url,
            list(doc.path),
            list(doc.labels),
            doc.version,
            doc.updated_at,
            hashlib.sha256(doc.markdown.encode()).hexdigest(),
        )
        await conn.execute(
            _UPSERT_VERSION,
            document_id,
            doc.version,
            doc.title,
            doc.markdown,
            hashlib.sha256(doc.markdown.encode()).hexdigest(),
            doc.updated_at,
        )
        await conn.execute("DELETE FROM chunks WHERE document_id = $1", document_id)
        await conn.executemany(
            _INSERT_CHUNK,
            [
                (
                    document_id,
                    c.ordinal,
                    c.heading,
                    c.text,
                    c.content_hash,
                    c.tokens,
                    embedder.model,
                    vectors[c.content_hash],
                )
                for c in chunks
            ],
        )
    reused = sum(1 for chunk in chunks if chunk.content_hash not in new_texts)
    return IndexResult(chunks=len(chunks), embedded=len(new_texts), reused=reused)


async def deactivate_document(pool: asyncpg.Pool, document_id: int, reason: str) -> None:
    """Take a document out of search. Its version history stays, so it can be shown or restored later."""
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "UPDATE documents SET active = false, inactive_reason = $2, indexed_at = now() WHERE id = $1",
            document_id,
            reason,
        )
        await conn.execute("DELETE FROM chunks WHERE document_id = $1", document_id)
