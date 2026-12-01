from __future__ import annotations

from pathlib import Path

import pytest

from app import db


class _Result:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class _MigrationConnection:
    def __init__(self):
        self.applied: set[str] = set()
        self.scripts: list[str] = []
        self.commits = 0

    def execute(self, query, params=None, **kwargs):
        normalized = " ".join(query.lower().split())
        if normalized.startswith("select 1 from sm27_schema_migrations"):
            name = params[0]
            return _Result((1,) if name in self.applied else None)
        if normalized.startswith("insert into sm27_schema_migrations"):
            self.applied.add(params[0])
            return _Result()
        if normalized.startswith("create table if not exists sm27_schema_migrations"):
            return _Result()
        self.scripts.append(query)
        return _Result()

    def commit(self):
        self.commits += 1


class _LockConnection:
    def __init__(self):
        self.calls: list[tuple[str, tuple | None]] = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def execute(self, query, params=None, **kwargs):
        self.calls.append((" ".join(query.lower().split()), params))
        return _Result()

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


def test_migrate_records_and_skips_successful_sql_files(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    sql_dir = tmp_path / "sql"
    app_dir.mkdir()
    sql_dir.mkdir()
    (app_dir / "db.py").write_text("", encoding="utf-8")
    (sql_dir / "002_second.sql").write_text("SELECT 2;", encoding="utf-8")
    (sql_dir / "001_first.sql").write_text("SELECT 1;", encoding="utf-8")
    monkeypatch.setattr(db, "__file__", str(app_dir / "db.py"))

    conn = _MigrationConnection()
    db.migrate(conn)

    assert conn.applied == {"001_first.sql", "002_second.sql"}
    assert conn.scripts == ["SELECT 1;", "SELECT 2;"]
    assert conn.commits == 1

    db.migrate(conn)

    assert conn.scripts == ["SELECT 1;", "SELECT 2;"]
    assert conn.commits == 2


def test_startup_lock_releases_session_lock_after_success():
    conn = _LockConnection()

    with db.startup_lock(conn):
        pass

    assert conn.calls[0][0] == "select pg_advisory_lock(%s, %s)"
    assert conn.calls[1][0] == "select pg_advisory_unlock(%s, %s)"
    assert conn.commits == 2
    assert conn.rollbacks == 0


def test_startup_lock_rolls_back_and_releases_after_failure():
    conn = _LockConnection()

    with pytest.raises(RuntimeError):
        with db.startup_lock(conn):
            raise RuntimeError("startup failed")

    assert conn.rollbacks == 1
    assert conn.calls[-1][0] == "select pg_advisory_unlock(%s, %s)"
    assert conn.commits == 1
