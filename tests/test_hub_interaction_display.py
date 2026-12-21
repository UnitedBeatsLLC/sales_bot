"""Regression: hub dashboard renders malformed interactions safely.

``hub/main.read_root`` passed raw ORM rows to the template, which
called ``interaction.timestamp.strftime(...)`` unconditionally and
compared ``tts_latency_ms > 0`` directly. ``mark_lead`` and the CSV
export already guard a missing timestamp, but the dashboard did not:
a NULL timestamp (hand-edited ``sirens.db``, legacy row) or a
NULL/non-finite latency raised out of rendering and took the whole
page down for one bad row. The display helpers must degrade instead,
mirroring ``_display_items``/``_display_promotions``.
"""
import datetime
import pathlib
import types

from hub.main import _display_interactions, _interaction_timestamp_text

TEMPLATE = (
    pathlib.Path(__file__).resolve().parent.parent
    / "hub" / "templates" / "index.html"
)


def _row(**overrides):
    base = {
        "id": 7,
        "timestamp": datetime.datetime(2026, 12, 14, 9, 30),
        "attributes": "blue jacket",
        "response": "pitch",
        "sales_framework": "Challenger Sales Framework",
        "tts_latency_ms": 120,
        "is_lead": True,
        "follow_up_notes": "call back",
        "feedback_score": 5,
    }
    base.update(overrides)
    return types.SimpleNamespace(**base)


def test_timestamp_text_formats_datetime_and_degrades_junk():
    assert _interaction_timestamp_text(
        datetime.datetime(2026, 12, 14, 9, 30)
    ) == "2026-12-14 09:30"
    assert _interaction_timestamp_text(None) == ""
    assert _interaction_timestamp_text(" 2026-12-14 09:30 ") == "2026-12-14 09:30"
    assert _interaction_timestamp_text(12345) == ""
    assert _interaction_timestamp_text(["2026-12-14"]) == ""


def test_display_interactions_handles_null_timestamp_and_latency():
    rows = _display_interactions([
        _row(timestamp=None, tts_latency_ms=None, feedback_score=None),
        _row(timestamp="2026-12-14 09:30", tts_latency_ms=float("nan")),
        _row(timestamp=object(), tts_latency_ms=float("inf"), feedback_score="junk"),
    ])
    assert [r["timestamp_text"] for r in rows] == ["", "2026-12-14 09:30", ""]
    assert [r["tts_latency_ms"] for r in rows] == [0, 0, 0]
    assert [r["feedback_score"] for r in rows] == [0, 5, 0]
    assert rows[0]["is_lead"] is True
    assert rows[0]["attributes"] == "blue jacket"


def test_display_interactions_coerces_container_text():
    rows = _display_interactions([
        _row(attributes={"x": 1}, response=["pitch"], sales_framework=None,
             follow_up_notes=None)
    ])
    assert rows[0]["attributes"] == ""
    assert rows[0]["response"] == ""
    assert rows[0]["sales_framework"] == "Unknown"
    assert rows[0]["follow_up_notes"] == ""


def test_template_uses_preformatted_timestamp_text():
    source = TEMPLATE.read_text(encoding="utf-8")
    assert "interaction.timestamp_text" in source
    assert "interaction.timestamp.strftime" not in source
