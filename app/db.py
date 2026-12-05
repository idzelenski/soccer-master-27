from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Generator
from urllib.parse import urlparse

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import settings

_pool: ConnectionPool | None = None


def _pool_connection_check(database_url: str):
    """Avoid one billable empty-query round trip per Prisma connection checkout.

    Psycopg calls this callback on each checkout. Its built-in
    check_connection() executes an empty query (conn.execute("")). Prisma
    counts one operation for each Query or Execute protocol message, so this
    ping consumes a Free-tier operation even though the SQL text is empty.
    Broken connections are detected by the first real query and the pool
    replaces them. Keep the health check for other database providers.
    """
    host = (urlparse(database_url).hostname or "").lower()
    is_prisma = host == "db.prisma.io" or host.endswith(".prisma.io")
    return None if is_prisma else ConnectionPool.check_connection


def _pool_max_size(database_url: str) -> int:
    """Keep spare direct connections on Prisma Free for backup/admin tools."""
    host = (urlparse(database_url).hostname or "").lower()
    is_prisma = host == "db.prisma.io" or host.endswith(".prisma.io")
    return 3 if is_prisma else 4


def pool() -> ConnectionPool:
    global _pool
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not configured")
    if _pool is None:
        _pool = ConnectionPool(
            conninfo=settings.database_url,
            min_size=0,
            max_size=_pool_max_size(settings.database_url),
            timeout=30,
            max_waiting=16,
            max_idle=60,
            check=_pool_connection_check(settings.database_url),
            kwargs={"row_factory": dict_row, "connect_timeout": 10, "keepalives": 1, "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3},
            open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def connection() -> Generator[psycopg.Connection, None, None]:
    with pool().connection() as conn:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


STARTUP_ADVISORY_LOCK_CLASS = 27027
STARTUP_ADVISORY_LOCK_ID = 1


@contextmanager
def startup_lock(conn: psycopg.Connection) -> Generator[None, None, None]:
    """Serialize schema migrations and startup repairs across overlapping app instances."""
    lock_key = (STARTUP_ADVISORY_LOCK_CLASS, STARTUP_ADVISORY_LOCK_ID)
    conn.execute("SELECT pg_advisory_lock(%s, %s)", lock_key)
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        try:
            conn.execute("SELECT pg_advisory_unlock(%s, %s)", lock_key)
            conn.commit()
        except BaseException:
            # Do not return a pooled connection that may still own the session lock.
            conn.close()
            raise


def migrate(conn: psycopg.Connection) -> None:
    migration_dir = Path(__file__).resolve().parent.parent / "sql"
    conn.execute(
        """CREATE TABLE IF NOT EXISTS sm27_schema_migrations (
               migration_name TEXT PRIMARY KEY,
               applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
           )"""
    )
    for migration in sorted(migration_dir.glob("*.sql")):
        already_applied = conn.execute(
            "SELECT 1 FROM sm27_schema_migrations WHERE migration_name=%s",
            (migration.name,),
        ).fetchone()
        if already_applied:
            continue
        sql = migration.read_text(encoding="utf-8").strip()
        if sql:
            # Execute the complete migration using PostgreSQL's simple-query protocol.
            # Splitting on semicolons corrupts valid SQL when a quoted string contains ';'.
            conn.execute(sql, prepare=False)
            conn.execute(
                "INSERT INTO sm27_schema_migrations (migration_name) VALUES (%s)",
                (migration.name,),
            )
    conn.commit()


def check_database() -> dict:
    with connection() as conn:
        row = conn.execute(
            "SELECT current_database() AS database, current_setting('server_version') AS version, now() AS server_time"
        ).fetchone()
        return dict(row)
