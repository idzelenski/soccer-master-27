from psycopg_pool import ConnectionPool

from app.db import _pool_connection_check


def test_prisma_postgres_skips_extra_connection_checkout_ping() -> None:
    assert _pool_connection_check(
        "postgresql://user:password@db.prisma.io:5432/postgres?sslmode=require"
    ) is None
    assert _pool_connection_check(
        "postgresql://user:password@pooled.db.prisma.io:5432/postgres?sslmode=require"
    ) is None


def test_non_prisma_database_keeps_connection_health_check() -> None:
    assert _pool_connection_check(
        "postgresql://user:password@ep-example.eu-central-1.aws.neon.tech/db"
    ) is ConnectionPool.check_connection
