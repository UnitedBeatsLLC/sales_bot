"""Regression: a malformed TTS latency metric must not drop hub logging.

``process_vlm_stream`` logged each interaction to the Hub from a
background task, but first parsed the ``TTS_LATENCY_METRIC`` payload
with a bare ``int(msg["data"].decode("utf-8"))``. Any non-integer
payload (float text, words, invalid UTF-8, or a non-bytes value) raised
out of that task before the Hub POST, so the interaction was silently
never logged. Latency parsing must degrade to 0 instead.
"""
from src.llm_client import _parse_tts_latency_ms


def test_integer_bytes_and_text_parse():
    assert _parse_tts_latency_ms(b"250") == 250
    assert _parse_tts_latency_ms("180") == 180
    assert _parse_tts_latency_ms(95) == 95
    assert _parse_tts_latency_ms(b"0") == 0


def test_float_payload_truncates_to_int_ms():
    assert _parse_tts_latency_ms(b"212.9") == 212
    assert _parse_tts_latency_ms("33.5") == 33


def test_malformed_payloads_degrade_to_zero():
    assert _parse_tts_latency_ms(b"fast") == 0
    assert _parse_tts_latency_ms("") == 0
    assert _parse_tts_latency_ms(None) == 0
    assert _parse_tts_latency_ms(["250"]) == 0
    assert _parse_tts_latency_ms({"ms": 250}) == 0


def test_invalid_utf8_bytes_degrade_to_zero():
    assert _parse_tts_latency_ms(b"\xff\xfe\x00bad") == 0
    assert _parse_tts_latency_ms(b"\xc3\x28") == 0


def test_non_finite_payloads_degrade_to_zero():
    assert _parse_tts_latency_ms(b"inf") == 0
    assert _parse_tts_latency_ms("nan") == 0
    assert _parse_tts_latency_ms("1e999") == 0


def test_direct_non_finite_floats_degrade_to_zero():
    # int(float("inf")) raises OverflowError, not ValueError: a numeric
    # payload from a decode_responses client or test fake must not raise
    # out of the hub-logging task and drop the interaction log.
    assert _parse_tts_latency_ms(float("inf")) == 0
    assert _parse_tts_latency_ms(float("-inf")) == 0
    assert _parse_tts_latency_ms(float("nan")) == 0


def test_bool_payload_degrades_to_zero():
    assert _parse_tts_latency_ms(True) == 0
    assert _parse_tts_latency_ms(False) == 0


def test_negative_latency_clamps_to_zero():
    assert _parse_tts_latency_ms(b"-5") == 0
    assert _parse_tts_latency_ms("-42.7") == 0
