"""Regression: one malformed debug voice payload must not kill STT input.

``process_audio_input`` decoded every message with a bare ``json.loads``
and called ``data.get(...)`` with no guard, so invalid JSON or a
non-object payload raised out of the listen loop and stopped all
``CUSTOMER_REPLY`` routing. Payload decoding must degrade to skip.
"""
from src.audio_input import _parse_voice_payload


def test_valid_object_payload_decodes():
    assert _parse_voice_payload('{"id": 7, "text": "hi"}') == {"id": 7, "text": "hi"}


def test_invalid_json_is_rejected():
    assert _parse_voice_payload("not-json{") is None
    assert _parse_voice_payload("") is None


def test_non_object_json_is_rejected():
    assert _parse_voice_payload("[1, 2, 3]") is None
    assert _parse_voice_payload('"a string"') is None
    assert _parse_voice_payload("42") is None
    assert _parse_voice_payload("null") is None
