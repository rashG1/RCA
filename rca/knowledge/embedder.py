"""Local embeddings.

Uses fastembed: ONNX models that run on CPU, download once, and never send text
anywhere. That matters twice over here — it keeps the system free to run, and it
means indexing a client's internal specifications does not ship them to a
third-party embedding API.

If fastembed is not installed the embedder reports itself unavailable and the
store silently falls back to keyword-only retrieval. Degraded, not broken.
"""

from __future__ import annotations

from typing import Iterable, Sequence


class Embedder:
    """Thin wrapper with lazy loading — the model is only pulled on first use."""

    def __init__(self, model_name: str = "BAAI/bge-small-en-v1.5") -> None:
        self.model_name = model_name
        self._model = None
        self._unavailable_reason = ""

    @property
    def available(self) -> bool:
        if self._model is not None:
            return True
        if self._unavailable_reason:
            return False
        try:
            from fastembed import TextEmbedding  # noqa: F401
        except ImportError:
            self._unavailable_reason = (
                "fastembed is not installed — install 'rca-copilot[rag]' for semantic search"
            )
            return False
        return True

    @property
    def reason(self) -> str:
        return self._unavailable_reason

    def _load(self):
        if self._model is None:
            from fastembed import TextEmbedding

            try:
                self._model = TextEmbedding(model_name=self.model_name)
            except Exception as exc:  # noqa: BLE001 — model download can fail offline
                self._unavailable_reason = f"could not load {self.model_name}: {exc}"
                raise
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._load()
        return [list(map(float, vector)) for vector in model.embed(list(texts))]

    def embed_query(self, text: str) -> list[float]:
        """Queries and documents use the same space for bge-small."""
        model = self._load()
        return list(map(float, next(iter(model.query_embed([text])))))

    def dimension(self) -> int:
        probe = self.embed(["dimension probe"])
        return len(probe[0]) if probe else 0


def batched(items: Iterable, size: int):
    batch = []
    for item in items:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch
