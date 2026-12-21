"""Regression: demo benchmark must hear plain LLM audio chunks.

``src/llm_client.py`` publishes ``AUDIO_CHUNK_READY`` with no node
suffix, while the stress harness publishes
``AUDIO_CHUNK_READY:<NODE_ID>``. ``src/demo_benchmark.py`` only
subscribed the suffixed shape, so a benchmark run against the real
edge orchestrator (``python3 -m src.main --mode edge``) never received
a chunk and always timed out with no TTFT measured. The subscription
set must cover both shapes, mirroring ``src/audio_output.py``. A
malformed chunk must also be skipped, not raise out of the listen
loop and kill the benchmark.
"""
from src.demo_benchmark import (
    BENCHMARK_AUDIO_CHANNELS,
    NODE_ID,
    _decode_benchmark_chunk,
    benchmark_audio_channels,
)


def test_plain_llm_chunk_is_heard():
    assert "AUDIO_CHUNK_READY" in BENCHMARK_AUDIO_CHANNELS


def test_suffixed_chunk_is_heard():
    assert f"AUDIO_CHUNK_READY:{NODE_ID}" in BENCHMARK_AUDIO_CHANNELS
    assert "AUDIO_CHUNK_READY:kiosk_benchmark" in benchmark_audio_channels("kiosk_benchmark")
    assert "AUDIO_CHUNK_READY:kiosk_default" in benchmark_audio_channels("kiosk_default")


def test_channels_are_exact_and_unique():
    channels = benchmark_audio_channels("kiosk_benchmark")
    assert channels == ("AUDIO_CHUNK_READY", "AUDIO_CHUNK_READY:kiosk_benchmark")
    assert len(set(BENCHMARK_AUDIO_CHANNELS)) == len(BENCHMARK_AUDIO_CHANNELS)


def test_unrelated_channels_are_not_heard():
    assert "CUSTOMER_DETECTED" not in BENCHMARK_AUDIO_CHANNELS
    assert "AUDIO_CHUNK_READY:" not in BENCHMARK_AUDIO_CHANNELS
    assert "AUDIO_CHUNK_READYY" not in benchmark_audio_channels("kiosk_benchmark")


def test_valid_chunks_decode_or_pass_through():
    assert _decode_benchmark_chunk(b"hello pitch") == "hello pitch"
    assert _decode_benchmark_chunk("hello pitch") == "hello pitch"
    assert _decode_benchmark_chunk(b"") == ""


def test_malformed_chunks_are_rejected():
    assert _decode_benchmark_chunk(b"\xff\xfe bad") is None
    assert _decode_benchmark_chunk(None) is None
    assert _decode_benchmark_chunk(123) is None
    assert _decode_benchmark_chunk(["chunk"]) is None
