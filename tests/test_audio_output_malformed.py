"""Regression: one malformed audio chunk must not kill speaker output.

``process_audio_chunks`` decoded every message with a bare
``message["data"].decode("utf-8")`` outside any per-message guard, so
invalid UTF-8 bytes (or a non-bytes payload) raised out of the listen
loop and stopped all speech; only ``CancelledError`` was caught. Chunk
decoding must degrade to skip, mirroring the analytics and audio-input
payload guards.
"""
from src.audio_output import _decode_audio_chunk


def test_valid_bytes_chunk_decodes():
    assert _decode_audio_chunk(b"Hello, check out these runners.") == (
        "Hello, check out these runners."
    )
    assert _decode_audio_chunk(b"") == ""


def test_valid_text_chunk_passes_through():
    assert _decode_audio_chunk("already text") == "already text"


def test_invalid_utf8_bytes_are_rejected():
    assert _decode_audio_chunk(b"\xff\xfe\x00bad") is None
    assert _decode_audio_chunk(b"\xc3\x28") is None


def test_non_bytes_payloads_are_rejected():
    assert _decode_audio_chunk(None) is None
    assert _decode_audio_chunk(42) is None
    assert _decode_audio_chunk(["chunk"]) is None
