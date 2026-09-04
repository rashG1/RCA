"""On-disk completion cache.

Investigations get re-run constantly while you tune a taxonomy rule or a prompt.
Caching on the exact (provider, model, system, prompt, schema) tuple makes the
second run of the same sheet effectively free and instant, which is what makes
iterating on this system pleasant instead of expensive.

SQLite, no server, no dependency.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .base import LLMResponse

_SCHEMA = """
CREATE TABLE IF NOT EXISTS completions (
    key           TEXT PRIMARY KEY,
    provider      TEXT NOT NULL,
    model         TEXT NOT NULL,
    text          TEXT NOT NULL,
    input_tokens  INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    stop_reason   TEXT DEFAULT '',
    created_at    TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


class CompletionCache:
    def __init__(self, directory: str | Path) -> None:
        self.path = Path(directory)
        self.path.mkdir(parents=True, exist_ok=True)
        self._db = self.path / "completions.sqlite"
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def key(
        provider: str,
        model: str,
        system: str,
        prompt: str,
        schema: dict[str, Any] | None,
    ) -> str:
        payload = json.dumps(
            {
                "provider": provider,
                "model": model,
                "system": system,
                "prompt": prompt,
                "schema": schema,
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> LLMResponse | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM completions WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        return LLMResponse(
            text=row["text"],
            model=row["model"],
            input_tokens=row["input_tokens"],
            output_tokens=row["output_tokens"],
            stop_reason=row["stop_reason"],
            cached=True,
        )

    def put(self, key: str, provider: str, response: LLMResponse) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO completions "
                "(key, provider, model, text, input_tokens, output_tokens, stop_reason) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    key,
                    provider,
                    response.model,
                    response.text,
                    response.input_tokens,
                    response.output_tokens,
                    response.stop_reason,
                ),
            )

    def clear(self) -> int:
        with self._lock, self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM completions").fetchone()[0]
            conn.execute("DELETE FROM completions")
        return int(count)
