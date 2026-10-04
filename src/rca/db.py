"""PostgreSQL: the connection pool, and the SQL migrations in rca/migrations, applied in file-name order."""

from __future__ import annotations

from importlib.resources import files

import asyncpg

_MIGRATION_LOCK = 7_301_001  # advisory lock id, so two processes starting together don't migrate twice


async def migrate(dsn: str) -> list[str]:
    """Apply the migrations that haven't run yet, each in its own transaction. Returns their names."""
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("SELECT pg_advisory_lock($1)", _MIGRATION_LOCK)
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        applied = {row["name"] for row in await conn.fetch("SELECT name FROM schema_migrations")}
        new: list[str] = []
        for file in sorted(files("rca.migrations").iterdir(), key=lambda f: f.name):
            if file.name.endswith(".sql") and file.name not in applied:
                async with conn.transaction():
                    await conn.execute(file.read_text(encoding="utf-8"))
                    await conn.execute("INSERT INTO schema_migrations (name) VALUES ($1)", file.name)
                new.append(file.name)
        return new
    finally:
        await conn.close()  # also releases the advisory lock


async def open_pool(dsn: str) -> asyncpg.Pool:
    await migrate(dsn)
    return await asyncpg.create_pool(dsn, min_size=1, max_size=10)
