"""Regression: funnel must hear text (str) Redis messages, not only bytes.

``process_analytics`` called ``message["channel"].decode("utf-8")`` and
``message["data"].decode("utf-8")`` per message. Redis clients with
``decode_responses=True`` (and test fakes, as in
``test_main_orchestrator``) deliver ``str``, so every event raised
``AttributeError``, was logged as unprocessable, and was skipped; the
funnel silently recorded nothing. The LLM listener
(``_decode_detection_payload``) and speaker output
(``_decode_audio_chunk``) already accept both shapes.
"""
import pathlib

from src.analytics import _channel_name, _parse_event_payload

ANALYTICS_PY = pathlib.Path(__file__).resolve().parent.parent / "src" / "analytics.py"


def test_channel_name_accepts_bytes_and_text():
    assert _channel_name(b"CUSTOMER_DETECTED:kiosk_default") == (
        "CUSTOMER_DETECTED:kiosk_default"
    )
    assert _channel_name("CUSTOMER_DETECTED") == "CUSTOMER_DETECTED"
    assert _channel_name(b"") == ""


def test_channel_name_rejects_malformed_values():
    assert _channel_name(b"\xff\xfe") is None
    assert _channel_name(None) is None
    assert _channel_name(42) is None
    assert _channel_name(["CUSTOMER_DETECTED"]) is None


def test_event_payload_accepts_bytes_and_text():
    assert _parse_event_payload(b'{"id": 7}') == {"id": 7}
    assert _parse_event_payload('{"id": 7}') == {"id": 7}
    assert _parse_event_payload(b"\xff\xfe") is None
    assert _parse_event_payload(None) is None


def test_analytics_loop_uses_text_tolerant_decoding():
    source = ANALYTICS_PY.read_text(encoding="utf-8")
    assert '_channel_name(message["channel"])' in source
    assert '_parse_event_payload(message["data"])' in source
    assert 'message["data"].decode' not in source
    assert 'message["channel"].decode' not in source
