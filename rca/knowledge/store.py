"""Hybrid retrieval: BM25 + vectors, fused with Reciprocal Rank Fusion.

Pure vector search is the standard mistake in RAG systems. It reliably fails on
exactly the queries this system asks most — ones containing a literal identifier
like ``setSystemState`` or ``deal_split_v2``, where an embedding blurs the token
that mattered. Pure keyword search fails on the paraphrase queries. Running both
and fusing the ranks recovers most of what either leg misses.

RRF is used rather than score normalisation because BM25 scores and cosine
similarities are not on comparable scales, and rank position is the only thing
the two legs genuinely agree on.

Everything persists as plain JSONL plus an optional LanceDB table, so the index
is inspectable with a text editor and rebuilding it is never scary.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from .chunker import Chunk
from .embedder import Embedder

_TOKEN = re.compile(r"[A-Za-z0-9_]+")


def _list_tables(db) -> list[str]:
    """LanceDB renamed ``table_names()`` to ``list_tables()``. Support both, so
    the store keeps working across the versions a client might already have."""
    lister = getattr(db, "list_tables", None) or getattr(db, "table_names", None)
    try:
        return list(lister()) if lister else []
    except Exception:  # noqa: BLE001 — an unreadable index is not fatal
        return []


def tokenize(text: str) -> list[str]:
    """Lower-cased tokens, with camelCase and snake_case also split apart.

    ``setSystemState`` yields ``setsystemstate``, ``set``, ``system``, ``state``
    so the keyword leg matches both an exact identifier and a prose paraphrase.
    """
    tokens: list[str] = []
    for raw in _TOKEN.findall(text or ""):
        lowered = raw.lower()
        tokens.append(lowered)
        parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]+|[a-z]+|\d+", raw)
        if len(parts) > 1:
            tokens.extend(p.lower() for p in parts)
        if "_" in lowered:
            tokens.extend(p for p in lowered.split("_") if p)
    return tokens


@dataclass
class SearchHit:
    chunk: Chunk
    score: float
    #: Which legs found it — useful when explaining retrieval to a user.
    matched_by: tuple[str, ...] = ()


class HybridStore:
    """Persistent chunk store with keyword and (optional) vector retrieval."""

    #: RRF damping constant. 60 is the value from the original paper and is not
    #: worth tuning without an evaluation set.
    RRF_K = 60

    def __init__(
        self,
        index_dir: str | Path,
        embedder: Embedder | None = None,
        *,
        vector_weight: float = 0.5,
    ) -> None:
        self.index_dir = Path(index_dir)
        self.index_dir.mkdir(parents=True, exist_ok=True)
        self.chunks_path = self.index_dir / "chunks.jsonl"
        self.manifest_path = self.index_dir / "manifest.json"
        self.embedder = embedder or Embedder()
        self.vector_weight = max(0.0, min(1.0, vector_weight))

        self.chunks: list[Chunk] = []
        self._bm25 = None
        self._table = None
        self._vectors_ready = False
        self.notes: list[str] = []

    # -- persistence ---------------------------------------------------- #

    @property
    def exists(self) -> bool:
        return self.chunks_path.exists()

    def load(self) -> HybridStore:
        if not self.chunks_path.exists():
            return self
        self.chunks = [
            Chunk.from_dict(json.loads(line))
            for line in self.chunks_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self._build_bm25()
        self._open_vector_table()
        return self

    def write(self, chunks: list[Chunk], manifest: dict) -> None:
        self.chunks = chunks
        with self.chunks_path.open("w", encoding="utf-8") as handle:
            for chunk in chunks:
                handle.write(json.dumps(chunk.to_dict(), ensure_ascii=False) + "\n")
        self.manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        self._build_bm25()

    def manifest(self) -> dict:
        if not self.manifest_path.exists():
            return {}
        try:
            return json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    # -- keyword leg ---------------------------------------------------- #

    def _build_bm25(self) -> None:
        if not self.chunks:
            self._bm25 = None
            return
        try:
            from rank_bm25 import BM25Okapi
        except ImportError:
            self._bm25 = None
            self.notes.append("rank_bm25 missing — keyword search unavailable")
            return
        self._bm25 = BM25Okapi([tokenize(c.text) for c in self.chunks])

    def _keyword_ranking(self, query: str, limit: int) -> list[tuple[int, float]]:
        if self._bm25 is None or not self.chunks:
            return []
        scores = self._bm25.get_scores(tokenize(query))
        ranked = sorted(enumerate(scores), key=lambda pair: -pair[1])
        return [(i, float(s)) for i, s in ranked[:limit] if s > 0]

    # -- vector leg ----------------------------------------------------- #

    def _open_vector_table(self) -> None:
        if not self.embedder.available:
            self.notes.append(self.embedder.reason or "embeddings unavailable")
            return
        try:
            import lancedb
        except ImportError:
            self.notes.append("lancedb is not installed — semantic search disabled")
            return
        try:
            db = lancedb.connect(str(self.index_dir / "lancedb"))
            if "specs" in _list_tables(db):
                self._table = db.open_table("specs")
                self._vectors_ready = True
        except Exception as exc:  # noqa: BLE001
            self.notes.append(f"could not open the vector index: {exc}")

    def build_vectors(self, progress=None) -> bool:
        """(Re)build the vector index. Returns False if it could not be built."""
        if not self.chunks:
            return False
        if not self.embedder.available:
            self.notes.append(self.embedder.reason)
            return False
        try:
            import lancedb
            import pyarrow  # noqa: F401
        except ImportError:
            self.notes.append(
                "lancedb/pyarrow not installed — install 'rca-copilot[rag]' for semantic search"
            )
            return False

        try:
            vectors = []
            texts = [c.text for c in self.chunks]
            for start in range(0, len(texts), 64):
                batch = texts[start : start + 64]
                vectors.extend(self.embedder.embed(batch))
                if progress:
                    progress(min(start + len(batch), len(texts)), len(texts))

            rows = [
                {
                    "id": chunk.id,
                    "vector": vector,
                    "ordinal": index,
                    "source_path": chunk.source_path,
                }
                for index, (chunk, vector) in enumerate(zip(self.chunks, vectors))
            ]
            db = lancedb.connect(str(self.index_dir / "lancedb"))
            if "specs" in _list_tables(db):
                db.drop_table("specs")
            self._table = db.create_table("specs", data=rows)
            self._vectors_ready = True
            return True
        except Exception as exc:  # noqa: BLE001 — indexing must never be fatal
            self.notes.append(f"vector index build failed: {exc}")
            return False

    def _vector_ranking(self, query: str, limit: int) -> list[tuple[int, float]]:
        if not self._vectors_ready or self._table is None:
            return []
        try:
            vector = self.embedder.embed_query(query)
            results = self._table.search(vector).limit(limit).to_list()
        except Exception as exc:  # noqa: BLE001
            self.notes.append(f"vector search failed, using keywords only: {exc}")
            return []
        ranked: list[tuple[int, float]] = []
        for row in results:
            ordinal = int(row.get("ordinal", -1))
            if 0 <= ordinal < len(self.chunks):
                distance = float(row.get("_distance", 0.0))
                ranked.append((ordinal, 1.0 / (1.0 + distance)))
        return ranked

    # -- fusion --------------------------------------------------------- #

    @property
    def semantic_enabled(self) -> bool:
        return self._vectors_ready

    def search(self, query: str, top_k: int = 6) -> list[SearchHit]:
        if not query.strip() or not self.chunks:
            return []

        pool = max(top_k * 4, 20)
        keyword = self._keyword_ranking(query, pool)
        vector = self._vector_ranking(query, pool) if self.vector_weight > 0 else []

        fused: dict[int, float] = {}
        origins: dict[int, set[str]] = {}

        for weight, ranking, label in (
            (1.0 - self.vector_weight, keyword, "keyword"),
            (self.vector_weight, vector, "semantic"),
        ):
            if weight <= 0:
                continue
            for rank, (index, _score) in enumerate(ranking):
                fused[index] = fused.get(index, 0.0) + weight / (self.RRF_K + rank + 1)
                origins.setdefault(index, set()).add(label)

        if not fused:
            return []

        # Scale to a readable 0..1 so report scores mean something to a human.
        best = max(fused.values()) or 1.0
        ordered = sorted(fused.items(), key=lambda pair: -pair[1])[:top_k]
        return [
            SearchHit(
                chunk=self.chunks[index],
                score=round(score / best, 4),
                matched_by=tuple(sorted(origins.get(index, ()))),
            )
            for index, score in ordered
        ]

    def describe(self) -> str:
        mode = "hybrid (keyword + semantic)" if self._vectors_ready else "keyword only"
        return f"{len(self.chunks)} chunks · {mode}"


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0
