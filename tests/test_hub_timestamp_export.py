"""Regression: hub lead/CSV paths survive a string interaction timestamp.

``read_root`` was fixed to render timestamps via
``_interaction_timestamp_text``, but ``mark_lead`` still called
``interaction.timestamp.strftime(...)`` and the CSV export called
``item.timestamp.isoformat()``, each guarded only for a missing value.
A string the SQLite dialect returns unparsed (hand-edited or legacy
``sirens.db`` row) raised ``AttributeError`` there -- in ``mark_lead``
after the lead was already committed, and in the export as a 500.
"""
import datetime
import pathlib

from hub.main import _interaction_timestamp_iso, _interaction_timestamp_text

MAIN = pathlib.Path(__file__).resolve().parent.parent / "hub" / "main.py"


def test_timestamp_iso_keeps_datetime_format_and_degrades_junk():
    assert _interaction_timestamp_iso(
        datetime.datetime(2026, 12, 14, 9, 30)
    ) == "2026-12-14T09:30:00"
    assert _interaction_timestamp_iso(None) == ""
    assert _interaction_timestamp_iso(" 2026-12-14 09:30 ") == "2026-12-14 09:30"
    assert _interaction_timestamp_iso(12345) == ""
    assert _interaction_timestamp_iso(["2026-12-14"]) == ""


def test_timestamp_text_used_for_lead_payload_degrades_string():
    # mark_lead's webhook payload shape: '%Y-%m-%d %H:%M' or the raw string.
    assert _interaction_timestamp_text(
        datetime.datetime(2026, 12, 14, 9, 30)
    ) == "2026-12-14 09:30"
    assert _interaction_timestamp_text("2026-12-14 09:30") == "2026-12-14 09:30"
    assert _interaction_timestamp_text(None) == ""


def test_no_raw_timestamp_method_calls_remain_outside_helpers():
    source = MAIN.read_text(encoding="utf-8")
    # Only the two helpers may call strftime/isoformat on a timestamp value.
    assert "interaction.timestamp.strftime" not in source
    assert "item.timestamp.isoformat" not in source
    assert "_interaction_timestamp_text(interaction.timestamp)" in source
    assert "_interaction_timestamp_iso(item.timestamp)" in source
