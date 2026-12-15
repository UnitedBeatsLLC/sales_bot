"""Regression: analytics must start on a fresh checkout.

``DB_FILE`` is ``data/analytics.db`` and ``data/`` is not in the tree, so
``sqlite3.connect`` raised ``OperationalError: unable to open database
file`` in ``init_db`` (called at ``process_analytics`` startup) and killed
the service before it subscribed. ``init_db`` and ``update_funnel`` must
create the parent directory first.
"""
import sqlite3

from src import analytics


def test_init_db_creates_missing_parent_dir(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    assert not db_file.parent.exists()
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))

    analytics.init_db()

    assert db_file.exists()
    conn = sqlite3.connect(str(db_file))
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='funnel'"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None


def test_update_funnel_after_init_on_fresh_dir(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))

    analytics.init_db()
    analytics.update_funnel(7, "kiosk_default", "APPROACHED", "", "DEFAULT")

    conn = sqlite3.connect(str(db_file))
    try:
        row = conn.execute(
            "SELECT status FROM funnel WHERE session_id=7 AND node_id='kiosk_default'"
        ).fetchone()
    finally:
        conn.close()
    assert row == ("APPROACHED",)
