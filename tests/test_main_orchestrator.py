"""Regression: the kiosk orchestrator must start on the current modules.

``src/main.py`` imported ``process_video_stream`` and ``handle_events``,
which the v1.5.1 vision/LLM modules do not provide, so the orchestrator
(and the tray app's kiosk process) died with ImportError at startup.
Vision now offers ``start_vision_loop(redis_url)`` and the LLM offers
the single-shot ``process_vlm_stream``; ``handle_events`` is the LLM
listener that bridges them, hearing both detection channel shapes
like analytics and audio output already do. Publishers are untouched.
"""
import fnmatch
import pathlib

import src.llm_client as llm_client
from src.llm_client import DETECTION_CHANNEL_PATTERNS, handle_events

MAIN_PY = pathlib.Path(__file__).resolve().parent.parent / "src" / "main.py"


def _hears(channel):
    return any(
        fnmatch.fnmatchcase(channel, pattern)
        for pattern in DETECTION_CHANNEL_PATTERNS
    )


def test_detection_patterns_hear_both_shapes():
    assert _hears("CUSTOMER_DETECTED")
    assert _hears("CUSTOMER_DETECTED:kiosk_default")
    assert not _hears("AUDIO_CHUNK_READY")
    assert not _hears("CUSTOMER_DETECTEDX")


def test_main_uses_current_entry_points():
    source = MAIN_PY.read_text(encoding="utf-8")
    assert "from src.vision import start_vision_loop" in source
    assert "start_vision_loop(redis_url)" in source
    assert "handle_events()" in source
    assert "process_video_stream" not in source


class _FakePubSub:
    def __init__(self, messages):
        self.messages = messages
        self.patterns = ()

    async def psubscribe(self, *patterns):
        self.patterns = patterns

    async def listen(self):
        for message in self.messages:
            yield message


class _FakeRedis:
    def __init__(self, messages):
        self.pubsub_obj = _FakePubSub(messages)
        self.closed = False

    def pubsub(self):
        return self.pubsub_obj

    async def aclose(self):
        self.closed = True


async def test_handle_events_processes_valid_and_skips_malformed(monkeypatch):
    calls = []

    async def fake_stream(payload, client):
        calls.append(payload)
        return "pitch"

    monkeypatch.setattr(llm_client, "process_vlm_stream", fake_stream)
    fake = _FakeRedis(
        [
            {"type": "psubscribe", "data": b"ignored"},
            {"type": "pmessage", "data": b'{"id": 1}'},
            {"type": "pmessage", "data": b"\xff\xfe bad"},
            {"type": "pmessage", "data": '{"id": 2}'},
        ]
    )

    await handle_events(fake)

    assert calls == ['{"id": 1}', '{"id": 2}']
    assert fake.pubsub_obj.patterns == DETECTION_CHANNEL_PATTERNS
    assert fake.closed is False  # Caller-supplied client stays caller-owned.
