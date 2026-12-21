"""Regression: the LLM detection listener must release its pub/sub.

``handle_events`` pattern-subscribes a pub/sub and, on exit, only
closed a client it owned. With a caller-supplied client (which the
docstring says stays caller-owned) the subscription and its pooled
connection leaked for the life of that client, so a reused client kept
the detection subscription after the listener had stopped. The
per-interaction latency pub/sub in the same module already releases
via ``_release_pubsub``; the long-lived listener must do the same,
without closing the caller's client and without a release failure
taking the listener down.
"""
import src.llm_client as llm_client
from src.llm_client import handle_events


class _FakePubSub:
    def __init__(self, messages, fail_release=False):
        self.messages = list(messages)
        self.patterns = ()
        self.calls = []
        self.fail_release = fail_release

    async def psubscribe(self, *patterns):
        self.patterns = patterns

    async def unsubscribe(self):
        self.calls.append("unsubscribe")
        if self.fail_release:
            raise RuntimeError("redis hiccup")

    async def aclose(self):
        self.calls.append("aclose")
        if self.fail_release:
            raise RuntimeError("redis hiccup")

    async def listen(self):
        for message in self.messages:
            yield message


class _FakeRedis:
    def __init__(self, messages=(), fail_release=False):
        self.pubsub_obj = _FakePubSub(messages, fail_release=fail_release)
        self.closed = False

    def pubsub(self):
        return self.pubsub_obj

    async def publish(self, channel, data):
        pass

    async def aclose(self):
        self.closed = True


def _stub_stream(monkeypatch):
    calls = []

    async def fake_stream(payload, client):
        calls.append(payload)
        return "pitch"

    monkeypatch.setattr(llm_client, "process_vlm_stream", fake_stream)
    return calls


async def test_listener_releases_pubsub_but_not_caller_client(monkeypatch):
    calls = _stub_stream(monkeypatch)
    fake = _FakeRedis(
        [{"type": "pmessage", "data": b'{"id": 1}'}]
    )

    await handle_events(fake)

    assert calls == ['{"id": 1}']
    assert fake.pubsub_obj.calls == ["unsubscribe", "aclose"]
    assert fake.closed is False  # Caller-supplied client stays caller-owned.


async def test_listener_release_failure_does_not_break_processing(monkeypatch):
    calls = _stub_stream(monkeypatch)
    fake = _FakeRedis(
        [{"type": "pmessage", "data": b'{"id": 2}'}], fail_release=True
    )

    await handle_events(fake)

    assert calls == ['{"id": 2}']
    assert fake.pubsub_obj.calls == ["unsubscribe", "aclose"]


async def test_listener_closes_only_its_own_client(monkeypatch):
    _stub_stream(monkeypatch)
    fake = _FakeRedis([{"type": "pmessage", "data": b'{"id": 3}'}])
    monkeypatch.setattr(llm_client.redis, "from_url", lambda url: fake)

    await handle_events()

    assert fake.pubsub_obj.calls == ["unsubscribe", "aclose"]
    assert fake.closed is True
