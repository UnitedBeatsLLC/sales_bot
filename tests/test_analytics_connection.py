"""Regression: analytics SQLite writes must survive concurrent kiosks.

``src/analytics.py`` opened a bare ``sqlite3.connect(DB_FILE)`` per
funnel event, so concurrent writers from multiple kiosks could fail
with "database is locked" and readers blocked the single writer.
Connections now mirror ``hub/database.py``: WAL journal mode, NORMAL
synchronous, and a 5s busy timeout (plus the connect timeout), so
writers queue briefly instead of raising.

Hermetic: a tmp DB file and threads calling the real ``update_funnel``;
no live Redis, network, or API key is needed.
"""
import sqlite3
import threading

from src import analytics


def _pragma(db_file, name):
    conn = sqlite3.connect(str(db_file))
    try:
        return conn.execute(f"PRAGMA {name}").fetchone()[0]
    finally:
        conn.close()


def test_analytics_connections_use_wal_and_busy_timeout(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))

    analytics.init_db()
    analytics.update_funnel(7, "kiosk_default", "APPROACHED", "", "DEFAULT")

    # journal_mode persists on the file; busy_timeout is per-connection,
    # so read it back through the module's own connection factory path.
    assert str(_pragma(db_file, "journal_mode")).lower() == "wal"
    conn = analytics._connect()
    try:
        analytics._apply_connection_pragmas(conn)
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    finally:
        conn.close()


def test_concurrent_funnel_writers_do_not_lock_each_other(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))
    analytics.init_db()

    errors = []

    def write_batch(base):
        try:
            for offset in range(10):
                analytics.update_funnel(
                    base + offset, "kiosk_default", "APPROACHED", "", "DEFAULT"
                )
        except Exception as exc:  # collected and asserted below
            errors.append(exc)

    threads = [
        threading.Thread(target=write_batch, args=(base,))
        for base in (0, 100, 200, 300)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not any(thread.is_alive() for thread in threads)
    assert errors == []
    conn = sqlite3.connect(str(db_file))
    try:
        count = conn.execute("SELECT COUNT(*) FROM funnel").fetchone()[0]
    finally:
        conn.close()
    assert count == 40
