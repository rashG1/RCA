"""Embeddings through Ollama. Vectors are stored in pgvector; rca.index.indexer reuses them by content hash."""

from __future__ import annotations

from itertools import batched
from typing import Protocol

import httpx

from rca.config import LlmConfig


class EmbeddingError(Exception):
    pass


class Embedder(Protocol):
    model: str

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...

    async def aclose(self) -> None: ...


def to_pgvector(vector: list[float]) -> str:
    """pgvector's text form, e.g. "[0.1,0.2]". Queries cast it with $n::text::vector."""
    return "[" + ",".join(map(str, vector)) + "]"


class OllamaEmbedder:
    batch_size = 32

    def __init__(self, config: LlmConfig, transport: httpx.AsyncBaseTransport | None = None) -> None:
        """`transport` is for tests. In production, `rca.runtime.open_runtime` passes a `RetryTransport`."""
        self.model = config.embed_model
        self._dims = config.embed_dims
        self._document_prefix = config.document_prefix
        self._query_prefix = config.query_prefix
        self._options = {"num_gpu": 0} if config.embed_on_cpu else {}
        self._http = httpx.AsyncClient(base_url=config.base_url, timeout=120, transport=transport)

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self._embed([self._document_prefix + text for text in texts])

    async def embed_query(self, text: str) -> list[float]:
        return (await self._embed([self._query_prefix + text]))[0]

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _embed(self, inputs: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for batch in batched(inputs, self.batch_size, strict=False):
            try:
                response = await self._http.post(
                    "/api/embed", json={"model": self.model, "input": list(batch), "options": self._options}
                )
            except httpx.TransportError as error:
                raise EmbeddingError(f"Ollama isn't reachable at {self._http.base_url}: {error}") from error
            if response.status_code == 404:
                raise EmbeddingError(f"Ollama doesn't have {self.model}. Run: ollama pull {self.model}")
            if response.is_error:
                raise EmbeddingError(f"Ollama returned HTTP {response.status_code}: {response.text[:200]}")
            for vector in response.json()["embeddings"]:
                if len(vector) != self._dims:
                    raise EmbeddingError(
                        f"{self.model} returns {len(vector)} dimensions; the index expects {self._dims}"
                    )
                vectors.append(vector)
        return vectors
