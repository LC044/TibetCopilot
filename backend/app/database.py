"""Ordered, atomic SQLite migrations shared by local and container deployments."""

import hashlib
import logging
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)
MIGRATIONS = Path(__file__).with_name("migrations")
DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "roadtrip.db"


def _backup(path: Path, version: int) -> None:
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = folder / f"{path.stem}-v{version}-{stamp}.db"
    partial = target.with_suffix(".partial")
    # The migration connection holds the writer lock. Back up via a separate reader.
    try:
        with closing(sqlite3.connect(path)) as reader, closing(sqlite3.connect(partial)) as dest:
            reader.backup(dest)
            if dest.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise RuntimeError(f"Backup integrity check failed: {partial}")
        partial.rename(target)
    finally:
        partial.unlink(missing_ok=True)
    logger.info("SQLite backup saved to %s", target)


def _authorize(action, *_):
    # Only the runner may control the enclosing transaction or database settings.
    if action in (sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT, sqlite3.SQLITE_PRAGMA,
                  sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _execute_sql(conn: sqlite3.Connection, sql: str) -> None:
    # executescript() implicitly commits. Let SQLite recognize trigger bodies and quoted semicolons.
    conn.set_authorizer(_authorize)
    try:
        start = 0
        for end, char in enumerate(sql, 1):
            if char == ";" and sqlite3.complete_statement(sql[start:end]):
                conn.execute(sql[start:end])
                start = end
        if sql[start:].strip():
            conn.execute(sql[start:])
    finally:
        conn.set_authorizer(None)


def migrate_database(path: Path = DEFAULT_DB) -> int:
    files = sorted(MIGRATIONS.glob("*.sql"))
    if not files:
        raise RuntimeError(f"Missing SQLite migrations in {MIGRATIONS}")
    history = []
    scripts = []
    for version, file in enumerate(files, 1):
        if not re.fullmatch(rf"{version:04d}_[a-z0-9_]+\.sql", file.name):
            raise RuntimeError(f"Expected migration {version:04d}, found {file.name}")
        sql = file.read_text(encoding="utf-8")
        scripts.append(sql)
        history.append((version, file.name, hashlib.sha256(sql.encode()).hexdigest()))

    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=30)) as conn, conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        if current > len(files):
            raise RuntimeError(f"Database v{current} is newer than supported v{len(files)}")
        if current == 0:
            if conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise RuntimeError(f"Refusing unversioned non-empty database: {path}")
            conn.execute("""
                CREATE TABLE schema_migrations (
                    version INTEGER PRIMARY KEY,
                    filename TEXT NOT NULL UNIQUE,
                    checksum TEXT NOT NULL,
                    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
        applied = conn.execute("SELECT version, filename, checksum FROM schema_migrations ORDER BY version").fetchall()
        if applied != history[:current]:
            raise RuntimeError(f"SQLite migration history mismatch: {path}")
        if current == len(files):
            return current
        if current:
            _backup(path, current)
        for version, name, checksum in history[current:]:
            logger.info("Applying SQLite migration %s", name)
            try:
                _execute_sql(conn, scripts[version - 1])
            except sqlite3.Error as exc:
                raise RuntimeError(f"SQLite migration {name} failed: {exc}") from exc
            conn.execute("INSERT INTO schema_migrations(version, filename, checksum) VALUES (?, ?, ?)",
                         (version, name, checksum))
            conn.execute(f"PRAGMA user_version = {version}")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("SQLite foreign key check failed")
    logger.info("SQLite migrated from v%d to v%d", current, len(files))
    return len(files)
