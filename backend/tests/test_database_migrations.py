import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from shutil import copyfile

import pytest

from app import database


@pytest.fixture
def db(tmp_path, monkeypatch):
    # Freeze this fixture at v2 so future migrations can use the same version numbers.
    scripts = tmp_path / "migrations"
    scripts.mkdir()
    for name in ("0001_initial.sql", "0002_g318_seed.sql"):
        copyfile(database.MIGRATIONS / name, scripts / name)
    monkeypatch.setattr(database, "MIGRATIONS", scripts)
    return tmp_path / "roadtrip.db"


def test_concurrent_first_boot_and_restart(db):
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(database.migrate_database, [db] * 4)) == [2] * 4
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT count(*) FROM milestones").fetchone()[0] > 40
        conn.execute("UPDATE milestones SET visited_at = 'today' WHERE id = 1")
        conn.commit()
        database.migrate_database(db)
        assert conn.execute("SELECT visited_at FROM milestones WHERE id = 1").fetchone() == ("today",)
    assert not (db.parent / "backups").exists()


def test_upgrade_with_wal_backup(db):
    database.migrate_database(db)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("INSERT INTO trip_meta(trip_id,current_day) VALUES ('trip', 7)")
        conn.commit()
        (database.MIGRATIONS / "0003_column.sql").write_text("ALTER TABLE trip_meta ADD COLUMN label TEXT;")
        (database.MIGRATIONS / "0004_fill.sql").write_text("UPDATE trip_meta SET label = 'a;b';")
        assert database.migrate_database(db) == 4
        assert conn.execute("SELECT current_day,label FROM trip_meta").fetchone() == (7, "a;b")
        assert database.migrate_database(db) == 4
    backup, = (db.parent / "backups").glob("*.db")
    with closing(sqlite3.connect(backup)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (2,)
        assert conn.execute("SELECT current_day FROM trip_meta").fetchone() == (7,)


@pytest.mark.parametrize("bad_sql", ["SELECT * FROM missing;", "COMMIT;"])
def test_failed_batch_rolls_back_schema_data_and_history(db, bad_sql):
    database.migrate_database(db)
    (database.MIGRATIONS / "0003_change.sql").write_text("CREATE TABLE extra(id); DELETE FROM milestones;")
    (database.MIGRATIONS / "0004_error.sql").write_text(bad_sql)
    with pytest.raises(RuntimeError, match="0004_error"):
        database.migrate_database(db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (2,)
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone() == (2,)
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='extra'").fetchone() is None
        assert conn.execute("SELECT 1 FROM milestones").fetchone()


def test_reject_changed_missing_or_newer_migrations(db):
    database.migrate_database(db)
    script = database.MIGRATIONS / "0002_g318_seed.sql"
    script.write_text("SELECT 1;")
    with pytest.raises(RuntimeError, match="history mismatch"):
        database.migrate_database(db)
    script.rename(database.MIGRATIONS / "0003_gap.sql")
    with pytest.raises(RuntimeError, match="Expected migration"):
        database.migrate_database(db)
    (database.MIGRATIONS / "0003_gap.sql").unlink()
    with pytest.raises(RuntimeError, match="newer"):
        database.migrate_database(db)


def test_reject_unversioned_database(db):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE unrelated(id)")
    with pytest.raises(RuntimeError, match="unversioned"):
        database.migrate_database(db)


def test_backup_failure_prevents_upgrade(db):
    database.migrate_database(db)
    (db.parent / "backups").touch()  # A file blocks creation of the backup directory.
    (database.MIGRATIONS / "0003_change.sql").write_text("DELETE FROM milestones;")
    with pytest.raises(FileExistsError):
        database.migrate_database(db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (2,)
        assert conn.execute("SELECT 1 FROM milestones").fetchone()
