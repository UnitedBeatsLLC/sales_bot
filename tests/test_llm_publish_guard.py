"""Regression: a failed audio-chunk publish must not kill the pitch.

``process_vlm_stream`` published chunks with a bare
``await redis_client.publish``, so a transient Redis failure raised
out of the stream: the remaining chunks were lost, the pitch returned
as empty, and the hub interaction log (created after the loop) never
ran. ``_publish_audio_chunk`` must report failure as False so the
caller skips that chunk, still returns the pitch, and still logs the
interaction, mirroring ``src/vision.py`` ``_publish_detection``.
Cancellation must still propagate.
"""
import asyncio
import json
from pathlib import Path

import pytest

import src.llm_client as llm_client
from src.llm_client import _publish_audio_chunk, process_vlm_stream

ROOT = Path(__file__).resolve().parents[1]
LLM_SOURCE = (ROOT / "src" / "llm_client.py").read_text(encoding="utf-8")


class _OkRedis:
    def __init__(self):
        self.published = []

    async def publish(self, channel, payload):
        self.published.append((channel, payload))


class _DownRedis:
    async def publish(self, channel, payload):
        raise ConnectionError("redis down")


class _CancelledRedis:
    async def publish(self, channel, payload):
        raise asyncio.CancelledError()


async def test_publish_audio_chunk_passes_chunk_through():
    client = _OkRedis()

    assert await _publish_audio_chunk(client, "hello there.") is True
    assert client.published == [("AUDIO_CHUNK_READY", "hello there.")]


async def test_publish_audio_chunk_survives_redis_failure():
    assert await _publish_audio_chunk(_DownRedis(), "hello there.") is False


async def test_publish_audio_chunk_propagates_cancellation():
    with pytest.raises(asyncio.CancelledError):
        await _publish_audio_chunk(_CancelledRedis(), "hello there.")


def test_stream_routes_through_guarded_publish():
    assert "_publish_audio_chunk(redis_client, chunk)" in LLM_SOURCE
    assert 'await redis_client.publish("AUDIO_CHUNK_READY", chunk)' not in LLM_SOURCE


class _EmptyPubSub:
    async def subscribe(self, *channels):
        pass

    async def unsubscribe(self):
        pass

    async def aclose(self):
        pass

    async def listen(self):
        return
        yield  # pragma: no cover - makes this an async generator


class _FailingPublishRedis(_DownRedis):
    def pubsub(self):
        return _EmptyPubSub()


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


async def test_stream_returns_pitch_and_logs_when_publish_fails(monkeypatch):
    monkeypatch.setattr(llm_client, "get_system_config", lambda: ("", "True"))
    monkeypatch.setattr(llm_client.httpx, "AsyncClient", _FakeHttpClient)
    _FakeHttpClient.posts = []

    payload = json.dumps(
        {"id": 1, "attributes": ["athletic runner"], "dwell_time_s": 1.0}
    )
    response = await process_vlm_stream(payload, _FailingPublishRedis())
    await asyncio.sleep(1.0)  # Let the background hub-log task finish.

    assert "SonicStride" in response
    assert _FakeHttpClient.posts
    url, body = _FakeHttpClient.posts[-1]
    assert url.endswith("/api/log_interaction")
    assert body["response"] == response
