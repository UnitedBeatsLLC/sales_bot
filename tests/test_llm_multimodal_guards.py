"""Regression: malformed promo/text input must not kill pitch building.

``format_multimodal_user_content`` indexed ``p.get(...)`` on every
``matched_promos`` entry, so a non-dict entry (or a non-list value such
as a bare string or dict) raised out of prompt building.
``chunk_text_stream`` likewise called ``.split`` on its input, so a
``None``/non-string response raised out of the streaming path. Both
must degrade: junk promos are dropped, valid promos still render, and
non-string text yields no chunks.
"""
from src.llm_client import chunk_text_stream, format_multimodal_user_content

PACKET = {"attributes": ["warm jacket"], "dwell_time_s": 3.0, "proximity": "near"}


def _text(parts):
    return parts[0]["text"]


def test_valid_promo_still_renders():
    parts = format_multimodal_user_content(
        PACKET,
        matched_promos=[{"rule_name": "Rain Sale", "discount_percent": 20, "description": "jackets"}],
    )
    assert "Rain Sale: 20.0% off (jackets)" in _text(parts)
    assert "Matched Dynamic Promotional Triggers" in _text(parts)


def test_non_dict_promo_entries_are_dropped():
    parts = format_multimodal_user_content(
        PACKET,
        matched_promos=[None, "oops", 42, {"rule_name": "Rain Sale", "discount_percent": 20}],
    )
    assert "Rain Sale: 20.0% off" in _text(parts)


def test_non_list_promos_are_ignored():
    for junk in ("Rain Sale", {"rule_name": "Rain Sale"}, 42, None):
        parts = format_multimodal_user_content(PACKET, matched_promos=junk)
        assert "Matched Dynamic Promotional Triggers" not in _text(parts)


def test_chunk_text_stream_splits_sentences():
    assert chunk_text_stream("Hello there. Come look!") == ["Hello there.", "Come look!"]
    assert chunk_text_stream("") == []


def test_chunk_text_stream_rejects_non_string():
    assert chunk_text_stream(None) == []
    assert chunk_text_stream(42) == []
    assert chunk_text_stream(["Hello."]) == []
    assert chunk_text_stream(b"Hello.") == []
