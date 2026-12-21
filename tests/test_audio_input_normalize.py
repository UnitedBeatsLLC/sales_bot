"""Regression: debug voice id/text must be republished as scalars.

``process_audio_input`` republished ``data.get("id")`` and
``data.get("text")`` verbatim into ``CUSTOMER_REPLY:<NODE_ID>``, so a
debug producer sending a nested object or list put a non-scalar id or
text into a payload whose consumers expect an int id and string text.
Normalization must degrade at the republication boundary, mirroring
``src/analytics.py`` coercion, without dropping the event.
"""
from src.audio_input import _voice_text, _voice_track_id


def test_track_id_passes_ints_and_numeric_strings():
    assert _voice_track_id(7) == 7
    assert _voice_track_id("7") == 7
    assert _voice_track_id(" 7 ") == 7
    assert _voice_track_id(7.0) == 7
    assert _voice_track_id("7.0") == 7


def test_track_id_junk_degrades_to_default():
    assert _voice_track_id(None) == 1
    assert _voice_track_id(True) == 1
    assert _voice_track_id(False) == 1
    assert _voice_track_id("") == 1
    assert _voice_track_id("nope") == 1
    assert _voice_track_id(7.5) == 1
    assert _voice_track_id(float("nan")) == 1
    assert _voice_track_id(float("inf")) == 1
    assert _voice_track_id({"id": 7}) == 1
    assert _voice_track_id([7]) == 1


def test_voice_text_passes_strings_and_numbers():
    assert _voice_text("hello") == "hello"
    assert _voice_text("") == ""
    assert _voice_text(42) == "42"
    assert _voice_text(4.5) == "4.5"


def test_voice_text_junk_degrades_to_empty():
    assert _voice_text(None) == ""
    assert _voice_text(True) == ""
    assert _voice_text(float("nan")) == ""
    assert _voice_text(float("inf")) == ""
    assert _voice_text({"text": "hi"}) == ""
    assert _voice_text(["hi"]) == ""
