"""Regression: STT input must hear text (str) Redis messages, not only bytes.

``process_audio_input`` called ``message["data"].decode("utf-8")`` per
message. Redis clients with ``decode_responses=True`` (and test fakes)
deliver ``str``, so every debug voice event raised ``AttributeError``,
was logged as unprocessable, and was skipped; no ``CUSTOMER_REPLY`` was
ever routed. ``_parse_voice_payload`` already parses both shapes via
``json.loads``; the loop must pass the raw payload through.
"""
import pathlib

from src.audio_input import _parse_voice_payload

AUDIO_INPUT_PY = (
    pathlib.Path(__file__).resolve().parent.parent / "src" / "audio_input.py"
)


def test_voice_payload_accepts_bytes_and_text():
    assert _parse_voice_payload(b'{"id": 7, "text": "hi"}') == {"id": 7, "text": "hi"}
    assert _parse_voice_payload('{"id": 7, "text": "hi"}') == {"id": 7, "text": "hi"}


def test_voice_payload_rejects_malformed_values():
    assert _parse_voice_payload(b"\xff\xfe") is None
    assert _parse_voice_payload(None) is None
    assert _parse_voice_payload(42) is None


def test_audio_input_loop_passes_raw_payload_to_parser():
    source = AUDIO_INPUT_PY.read_text(encoding="utf-8")
    assert '_parse_voice_payload(message["data"])' in source
    assert 'message["data"].decode' not in source
