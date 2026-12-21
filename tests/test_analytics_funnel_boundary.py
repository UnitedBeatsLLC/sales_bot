"""Regression: update_funnel coerces every bound value at the sqlite boundary.

``process_analytics`` already coerces the session id, node id, and
status before calling ``update_funnel``, but the function itself only
coerced ``last_message``/``strategy``. A direct caller passing a
container session id (or node/status) raised sqlite InterfaceError on
bind instead of recording the event degraded, and an empty node id
split the row from the ``kiosk_default`` rows the channel parser
defaults suffix-less channels to. Valid values pass through unchanged.
"""
import sqlite3

from src import analytics


def _row(db_file, session_id, node_id):
    conn = sqlite3.connect(str(db_file))
    try:
        return conn.execute(
            "SELECT session_id, node_id, status FROM funnel "
            "WHERE session_id=? AND node_id=?",
            (session_id, node_id),
        ).fetchone()
    finally:
        conn.close()


def test_update_funnel_records_container_session_id_as_zero(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))
    analytics.init_db()

    analytics.update_funnel({"id": 1}, "kiosk_default", "APPROACHED", "", "DEFAULT")
    analytics.update_funnel([2], "kiosk_default", "APPROACHED", "", "DEFAULT")

    assert _row(db_file, 0, "kiosk_default") == (0, "kiosk_default", "APPROACHED")


def test_update_funnel_coerces_string_and_float_session_ids(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))
    analytics.init_db()

    analytics.update_funnel("7", "kiosk_default", "ENGAGED", "hi")
    analytics.update_funnel(8.0, "kiosk_default", "CONVERTED")
    analytics.update_funnel(True, "kiosk_default", "APPROACHED")

    assert _row(db_file, 7, "kiosk_default") == (7, "kiosk_default", "ENGAGED")
    assert _row(db_file, 8, "kiosk_default") == (8, "kiosk_default", "CONVERTED")
    assert _row(db_file, 0, "kiosk_default") == (0, "kiosk_default", "APPROACHED")


def test_update_funnel_degrades_container_node_and_status(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))
    analytics.init_db()

    analytics.update_funnel(9, {"node": 1}, {"bad": "status"}, "hi")
    analytics.update_funnel(10, "", None, "hi")

    assert _row(db_file, 9, "kiosk_default") == (9, "kiosk_default", "")
    assert _row(db_file, 10, "kiosk_default") == (10, "kiosk_default", "")


def test_update_funnel_keeps_valid_values_unchanged(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))
    analytics.init_db()

    analytics.update_funnel(11, "kiosk_2", "OBJECTION_RAISED", "too pricey", "CHALLENGER")

    assert _row(db_file, 11, "kiosk_2") == (11, "kiosk_2", "OBJECTION_RAISED")
