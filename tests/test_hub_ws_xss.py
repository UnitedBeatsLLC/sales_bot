"""Regression: WS live-feed card must escape untrusted interaction fields."""
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / "hub" / "templates" / "index.html"


def _ws_card():
    text = TEMPLATE.read_text(encoding="utf-8")
    start = text.index("socket.onmessage")
    return text, text[start:]


def test_escape_html_helper_defined_before_ws():
    text, _ = _ws_card()
    assert "function escapeHtml(value)" in text
    assert text.index("function escapeHtml") < text.index("function initWebSocket")
    for entity in ["&amp;", "&lt;", "&gt;", "&quot;", "&#39;"]:
        assert entity in text


def test_no_raw_item_interpolation_in_ws_card():
    _, card = _ws_card()
    for field in ["attributes", "response", "sales_framework", "timestamp", "tts_latency_ms", "follow_up_notes"]:
        assert f"${{item.{field}}}" not in card, field
        assert f"escapeHtml(item.{field}" in card, field
    assert "${item.id}" not in card
    assert "escapeHtml(item.id)" in card
