"""Builds the specification index.

Incremental by content hash: re-running ``rca index`` after editing one spec
re-embeds one document, not the corpus. The manifest records exactly which files
went in and when, so a report can honestly state which version of the
documentation it reasoned against.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

from ..core.config import Config
from ..core.events import EventBus, Stage
from .chunker import Chunk, chunk_document
from .embedder import Embedder
from .store import HybridStore

#: Files we can read as text. Anything else is skipped with a note.
TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".adoc", ".html", ".json", ".yaml", ".yml"}


class SpecIndexer:
    def __init__(self, config: Config, bus: EventBus | None = None) -> None:
        self.config = config
        self.specs = config.sources.product_specs
        self.bus = bus or EventBus()

    def store(self) -> HybridStore:
        return HybridStore(
            self.config.resolve(self.specs.index_dir),
            Embedder(self.specs.embed_model),
            vector_weight=self.specs.vector_weight,
        )

    # ------------------------------------------------------------------ #

    def discover(self) -> list[Path]:
        found: list[Path] = []
        for root_spec in self.specs.paths:
            root = self.config.resolve(root_spec)
            if root.is_file():
                found.append(root)
                continue
            if not root.exists():
                self.bus.warn(Stage.INGEST, f"Spec path does not exist: {root}")
                continue
            for pattern in self.specs.globs:
                found.extend(p for p in root.glob(pattern) if p.is_file())
        return sorted(set(found))

    def build(self, force: bool = False) -> HybridStore:
        store = self.store()
        files = self.discover()

        if not files:
            self.bus.warn(
                Stage.INGEST,
                "No specification documents found — the product-spec source will be empty.",
            )
            store.write([], self._manifest([], 0))
            return store

        signature = self._signature(files)
        existing = store.manifest()
        if not force and existing.get("signature") == signature and store.exists:
            self.bus.info(Stage.INGEST, f"Spec index is up to date ({existing.get('chunks', 0)} chunks)")
            return store.load()

        chunks: list[Chunk] = []
        skipped: list[str] = []
        for path in files:
            if path.suffix.lower() not in TEXT_SUFFIXES:
                skipped.append(path.name)
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                self.bus.warn(Stage.INGEST, f"Could not read {path.name}: {exc}")
                continue
            if not text.strip():
                continue
            relative = self._display_path(path)
            chunks.extend(
                chunk_document(
                    text,
                    relative,
                    max_chars=self.specs.chunk_chars,
                    overlap=self.specs.chunk_overlap,
                    metadata={"absolute_path": str(path)},
                )
            )

        # Ordinals must be global: they are the join key into the vector table.
        for index, chunk in enumerate(chunks):
            chunk.ordinal = index

        store.write(chunks, self._manifest(files, len(chunks), signature))
        self.bus.info(Stage.INGEST, f"Indexed {len(chunks)} chunks from {len(files)} document(s)")
        if skipped:
            self.bus.warn(Stage.INGEST, f"Skipped {len(skipped)} non-text file(s)")

        if self.specs.vector_weight > 0:
            def progress(done: int, total: int) -> None:
                if done == total or done % 256 == 0:
                    self.bus.info(Stage.INGEST, f"Embedding {done}/{total} chunks")

            if store.build_vectors(progress):
                self.bus.success(Stage.INGEST, "Semantic index built")
            else:
                for note in store.notes:
                    self.bus.warn(Stage.INGEST, note)
                self.bus.warn(
                    Stage.INGEST,
                    "Falling back to keyword-only spec retrieval. Results stay usable, "
                    "just less tolerant of paraphrasing.",
                )
        return store

    # ------------------------------------------------------------------ #

    def _display_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.config.base_dir)).replace("\\", "/")
        except ValueError:
            return str(path).replace("\\", "/")

    def _signature(self, files: list[Path]) -> str:
        digest = hashlib.sha256()
        digest.update(
            f"{self.specs.chunk_chars}:{self.specs.chunk_overlap}:{self.specs.embed_model}".encode()
        )
        for path in files:
            try:
                stat = path.stat()
                digest.update(f"{path}|{stat.st_size}|{int(stat.st_mtime)}".encode())
            except OSError:
                continue
        return digest.hexdigest()[:16]

    def _manifest(self, files: list[Path], chunk_count: int, signature: str = "") -> dict:
        return {
            "built_at": datetime.now(timezone.utc).isoformat(),
            "signature": signature,
            "chunks": chunk_count,
            "documents": [self._display_path(p) for p in files],
            "embed_model": self.specs.embed_model,
            "chunk_chars": self.specs.chunk_chars,
        }
