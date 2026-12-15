"""Regression: audio output must hear plain LLM audio chunks.

``src/llm_client.py`` publishes ``AUDIO_CHUNK_READY`` with no node
suffix (asserted by ``tests/test_conversation.py``), while the
benchmark and stress harness publish ``AUDIO_CHUNK_READY:<NODE_ID>``.
Audio output only subscribed the suffixed shape, so every real
generated pitch was silently missed and never reached the speakers.
The subscription set must cover both shapes.
"""
from src.audio_output import AUDIO_CHANNELS, NODE_ID, audio_channels


def test_plain_llm_chunk_is_heard():
    assert "AUDIO_CHUNK_READY" in AUDIO_CHANNELS


def test_suffixed_chunk_is_heard():
    assert f"AUDIO_CHUNK_READY:{NODE_ID}" in AUDIO_CHANNELS
    assert "AUDIO_CHUNK_READY:kiosk_default" in audio_channels("kiosk_default")
    assert "AUDIO_CHUNK_READY:kiosk_benchmark" in audio_channels("kiosk_benchmark")


def test_channels_are_exact_and_unique():
    channels = audio_channels("kiosk_default")
    assert channels == ("AUDIO_CHUNK_READY", "AUDIO_CHUNK_READY:kiosk_default")
    assert len(set(AUDIO_CHANNELS)) == len(AUDIO_CHANNELS)


def test_unrelated_channels_are_not_heard():
    assert "CUSTOMER_DETECTED" not in AUDIO_CHANNELS
    assert "AUDIO_CHUNK_READY:" not in AUDIO_CHANNELS
    assert "AUDIO_CHUNK_READYY" not in audio_channels("kiosk_default")
