"""Regression: sqlite connections close even when a query fails.

``src/dashboard.py`` closed its funnel connection only after all three
queries succeeded, and ``src/analytics.py`` closed only after a
successful commit, so a missing ``funnel`` table (fresh checkout, or
analytics not yet started) leaked one connection per dashboard request
/ funnel event. ``verify_health.py`` already closes on every path; the
sqlite boundaries now do the same via ``contextlib.closing``.

These tests are hermetic: fake connections record ``close()`` and no
live Redis, network, or API key is needed.
"""
import sqlite3

import src.analytics as analytics
import src.dashboard as dashboard


class _FakeCursor:
    def __init__(self, error=None, rows=()):
        self.error = error
        self.rows = list(rows)

    def execute(self, *args, **kwargs):
        if self.error is not None:
            raise self.error
        return self

    def fetchall(self):
        return list(self.rows)


class _FakeConnection:
    def __init__(self, error=None, rows=()):
        self.cursor_obj = _FakeCursor(error=error, rows=rows)
        self.closed = False
        self.committed = False

    def cursor(self):
        return self.cursor_obj

    def commit(self):
        self.committed = True

    def close(self):
        self.closed = True


def _install_fake(monkeypatch, module, fake):
    monkeypatch.setattr(module.sqlite3, "connect", lambda *a, **k: fake)


async def test_dashboard_closes_connection_when_funnel_query_fails(monkeypatch):
    fake = _FakeConnection(error=sqlite3.OperationalError("no such table: funnel"))
    _install_fake(monkeypatch, dashboard, fake)

    html = await dashboard.read_dashboard()

    assert fake.closed is True
    # The page still renders its degraded funnel instead of raising.
    assert "Conversion Funnel Metrics" in html


async def test_dashboard_closes_connection_on_success(monkeypatch):
    fake = _FakeConnection(rows=[("APPROACHED", 3), ("ENGAGED", 1)])
    _install_fake(monkeypatch, dashboard, fake)

    html = await dashboard.read_dashboard()

    assert fake.closed is True
    assert "data: [3, 1, 0, 0]" in html


def test_update_funnel_closes_connection_when_insert_fails(monkeypatch):
    fake = _FakeConnection(error=sqlite3.OperationalError("no such table: funnel"))
    _install_fake(monkeypatch, analytics, fake)

    try:
        analytics.update_funnel(1, "kiosk_default", "APPROACHED")
    except sqlite3.OperationalError:
        pass
    else:
        raise AssertionError("a failing insert must still propagate")

    assert fake.closed is True


def test_init_db_closes_connection_when_create_fails(monkeypatch):
    fake = _FakeConnection(error=RuntimeError("disk full"))
    _install_fake(monkeypatch, analytics, fake)

    try:
        analytics.init_db()
    except RuntimeError:
        pass
    else:
        raise AssertionError("a failing create must still propagate")

    assert fake.closed is True


def test_funnel_write_still_persists_after_close_refactor(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))

    analytics.init_db()
    analytics.update_funnel(7, "kiosk_default", "APPROACHED", "", "DEFAULT")

    with sqlite3.connect(str(db_file)) as conn:
        row = conn.execute(
            "SELECT session_id, node_id, status FROM funnel"
        ).fetchone()
    assert row == (7, "kiosk_default", "APPROACHED")
