"""Regression: the per-interaction latency pub/sub must be released.

``process_vlm_stream``'s background hub log creates one pub/sub per
interaction to wait for ``TTS_LATENCY_METRIC``. It only called
``unsubscribe()``, which does not return the pub/sub's pooled Redis
connection, so a long-running kiosk leaked one connection per pitch.
The bare ``unsubscribe()`` also sat in a ``finally``, so a Redis
hiccup while unsubscribing raised into the outer handler and the hub
interaction log that followed was dropped. ``_release_pubsub`` must
unsubscribe and close, ignore release failures, tolerate clients
without ``aclose``, and let the streaming path use it.
"""
import asyncio
import pathlib

from src.llm_client import _release_pubsub

LLM_SOURCE = (
    pathlib.Path(__file__).resolve().parent.parent / "src" / "llm_client.py"
).read_text(encoding="utf-8")


class _FakePubSub:
    def __init__(self, fail_unsubscribe=False, fail_aclose=False):
        self.calls = []
        self.fail_unsubscribe = fail_unsubscribe
        self.fail_aclose = fail_aclose

    async def unsubscribe(self):
        self.calls.append("unsubscribe")
        if self.fail_unsubscribe:
            raise RuntimeError("redis hiccup")

    async def aclose(self):
        self.calls.append("aclose")
        if self.fail_aclose:
            raise RuntimeError("redis hiccup")


class _LegacyPubSub:
    """Pub/sub with unsubscribe but no aclose, like older test fakes."""

    def __init__(self):
        self.unsubscribed = False

    async def unsubscribe(self):
        self.unsubscribed = True


def test_release_unsubscribes_and_closes():
    pubsub = _FakePubSub()
    asyncio.run(_release_pubsub(pubsub))
    assert pubsub.calls == ["unsubscribe", "aclose"]


def test_release_tolerates_missing_aclose():
    pubsub = _LegacyPubSub()
    asyncio.run(_release_pubsub(pubsub))
    assert pubsub.unsubscribed is True


def test_release_failures_do_not_raise():
    pubsub = _FakePubSub(fail_unsubscribe=True, fail_aclose=True)
    asyncio.run(_release_pubsub(pubsub))
    assert pubsub.calls == ["unsubscribe", "aclose"]


def test_stream_releases_latency_pubsub():
    assert "await _release_pubsub(pubsub)" in LLM_SOURCE
    assert "await pubsub.unsubscribe()" not in LLM_SOURCE
