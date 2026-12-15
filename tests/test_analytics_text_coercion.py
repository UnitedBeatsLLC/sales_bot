"""Regression: funnel text/strategy must not raise on container payloads.

``process_analytics`` read ``text`` (CUSTOMER_REPLY / CUSTOMER_OBJECTION)
and nested ``strategy`` (CUSTOMER_DETECTED) straight from decoded JSON
and bound them into sqlite in ``update_funnel``. A dict or list there
raised InterfaceError, so an otherwise valid funnel event was logged as
unprocessable and skipped — the same failure ``_coerce_session_id``
fixed for the id. Text fields must degrade instead of raising.
"""
import sqlite3

from src import analytics
from src.analytics import _detection_strategy, _funnel_text


def test_funnel_text_passes_strings_through():
    assert _funnel_text("hello") == "hello"
    assert _funnel_text("") == ""


def test_funnel_text_degrades_unusable_values():
    assert _funnel_text(None) == ""
    assert _funnel_text(True) == ""
    assert _funnel_text({"text": "hi"}) == ""
    assert _funnel_text(["hi"]) == ""
    assert _funnel_text(float("nan")) == ""
    assert _funnel_text(float("inf")) == ""
    assert _funnel_text(None, "DEFAULT") == "DEFAULT"
    assert _funnel_text({"x": 1}, "DEFAULT") == "DEFAULT"


def test_funnel_text_keeps_numeric_text_form():
    assert _funnel_text(42) == "42"
    assert _funnel_text(1.5) == "1.5"


def test_strategy_degrades_container_values():
    assert _detection_strategy({"metadata": {"strategy": {"x": 1}}}) == "DEFAULT"
    assert _detection_strategy({"metadata": {"strategy": ["CHALLENGER"]}}) == "DEFAULT"
    assert _detection_strategy({"metadata": {"strategy": None}}) == "DEFAULT"
    assert _detection_strategy({"metadata": {"strategy": "  "}}) == "DEFAULT"


def test_strategy_keeps_valid_values():
    assert _detection_strategy({"metadata": {"strategy": "CHALLENGER"}}) == "CHALLENGER"
    assert _detection_strategy({"metadata": {"strategy": 7}}) == "7"


def test_update_funnel_records_event_with_container_text(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))
    analytics.init_db()

    analytics.update_funnel(7, "kiosk_default", "ENGAGED", {"bad": "text"}, ["bad"])

    conn = sqlite3.connect(str(db_file))
    try:
        row = conn.execute(
            "SELECT status, last_message FROM funnel "
            "WHERE session_id=7 AND node_id='kiosk_default'"
        ).fetchone()
    finally:
        conn.close()
    assert row == ("ENGAGED", "")


def test_update_funnel_keeps_numeric_strategy(tmp_path, monkeypatch):
    db_file = tmp_path / "data" / "analytics.db"
    monkeypatch.setattr(analytics, "DB_FILE", str(db_file))
    analytics.init_db()

    analytics.update_funnel(8, "kiosk_default", "APPROACHED", "", 123)

    conn = sqlite3.connect(str(db_file))
    try:
        row = conn.execute(
            "SELECT strategy FROM funnel WHERE session_id=8 AND node_id='kiosk_default'"
        ).fetchone()
    finally:
        conn.close()
    assert row == ("123",)
