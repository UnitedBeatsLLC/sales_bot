"""Regression: the detection-to-audio pipeline runs on the current API.

The old version patched ``src.llm_client.client.chat.completions.create``,
but ``llm_client`` has no module-level ``client`` (it builds an
``AsyncOpenAI`` per call), and it required a live Redis server. It also
expected chunks on ``AUDIO_CHUNK_READY:kiosk_default`` while the LLM
publishes the plain ``AUDIO_CHUNK_READY`` channel that
``src/audio_output.py`` already hears in both shapes.

These tests run the real ``handle_events`` -> ``process_vlm_stream``
path hermetically: a fake Redis client records publishes, the API key
is cleared so the deterministic fallback pitch is used, and the hub
HTTP post is stubbed. No live Redis, network, or API key is needed.
"""
import asyncio
import json

import src.llm_client as llm_client
from src.llm_client import handle_events


class _FakePubSub:
    def __init__(self, messages):
        self.messages = messages
        self.patterns = ()
        self.subscribed = ()

    async def psubscribe(self, *patterns):
        self.patterns = patterns

    async def subscribe(self, *channels):
        self.subscribed = channels

    async def unsubscribe(self):
        pass

    async def listen(self):
        for message in self.messages:
            yield message


class _FakeRedis:
    def __init__(self, messages=()):
        self.pubsub_obj = _FakePubSub(list(messages))
        self.published = []
        self.closed = False

    def pubsub(self):
        return self.pubsub_obj

    async def publish(self, channel, data):
        self.published.append((channel, data))

    async def aclose(self):
        self.closed = True


class _FakeHttpClient:
    posts = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, json=None):
        _FakeHttpClient.posts.append((url, json))
        return None


def _hermetic(monkeypatch):
    monkeypatch.setattr(llm_client, "get_system_config", lambda: ("", "True"))
    monkeypatch.setattr(llm_client.httpx, "AsyncClient", _FakeHttpClient)
    _FakeHttpClient.posts = []


async def test_pipeline_detection_produces_audio_chunks(monkeypatch):
    _hermetic(monkeypatch)
    payload = json.dumps(
        {"id": 1, "attributes": ["athletic runner"], "dwell_time_s": 1.0}
    )
    fake = _FakeRedis(
        [
            {"type": "psubscribe", "data": b"ignored"},
            {"type": "pmessage", "channel": b"CUSTOMER_DETECTED:kiosk_default", "data": payload},
        ]
    )

    await handle_events(fake)
    await asyncio.sleep(1.0)  # Let the background hub-log task finish.

    channels = [channel for channel, _ in fake.published]
    assert channels and all(c == "AUDIO_CHUNK_READY" for c in channels)
    pitch = " ".join(data for _, data in fake.published)
    assert "SonicStride" in pitch
    assert _FakeHttpClient.posts
    url, body = _FakeHttpClient.posts[-1]
    assert url.endswith("/api/log_interaction")
    assert body["response"] == pitch


async def test_pipeline_malformed_detection_produces_no_chunks(monkeypatch):
    _hermetic(monkeypatch)
    fake = _FakeRedis(
        [{"type": "pmessage", "channel": b"CUSTOMER_DETECTED", "data": b"\xff\xfe bad"}]
    )

    await handle_events(fake)

    assert fake.published == []
