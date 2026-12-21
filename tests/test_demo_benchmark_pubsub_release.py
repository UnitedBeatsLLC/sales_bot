"""Regression: the demo benchmark must release its pub/sub.

``src/demo_benchmark.run_benchmark`` subscribed a pub/sub and never
unsubscribed or closed it; ``main`` only closed the shared client,
which does not return the pub/sub's pooled connection. Every run --
including the normal ``wait_for`` timeout path that cancels the
listen loop -- leaked one Redis connection, unlike every sibling
listener (analytics/audio/LLM), which releases via ``_release_pubsub``.
The benchmark must unsubscribe then close its pub/sub on every exit,
and a release failure must not fail the benchmark. The shared client
stays owned by ``main``, so ``run_benchmark`` must not close it.
"""
import asyncio

from src import demo_benchmark


class _FakePubSub:
    def __init__(self, messages, fail_release=False):
        self.messages = list(messages)
        self.calls = []
        self.subscribed = ()
        self.fail_release = fail_release

    async def subscribe(self, *channels):
        self.subscribed = channels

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
        self.published = []
        self.closed = False

    def pubsub(self):
        return self.pubsub_obj

    async def publish(self, channel, data):
        self.published.append((channel, data))

    async def aclose(self):
        self.closed = True


async def test_benchmark_releases_pubsub_on_exit(monkeypatch):
    fake = _FakeRedis([{"type": "message", "data": b"hello pitch"}])
    monkeypatch.setattr(demo_benchmark, "r", fake)

    await demo_benchmark.run_benchmark()

    assert fake.published and fake.published[0][0].startswith("CUSTOMER_DETECTED")
    assert fake.pubsub_obj.calls == ["unsubscribe", "aclose"]
    assert fake.closed is False  # Shared client stays owned by main().


async def test_benchmark_release_failure_does_not_break_run(monkeypatch):
    fake = _FakeRedis(
        [{"type": "message", "data": b"still measured"}], fail_release=True
    )
    monkeypatch.setattr(demo_benchmark, "r", fake)

    await demo_benchmark.run_benchmark()

    assert fake.published
    assert fake.pubsub_obj.calls == ["unsubscribe", "aclose"]


async def test_benchmark_releases_pubsub_on_cancellation(monkeypatch):
    class _HangingPubSub(_FakePubSub):
        async def listen(self):
            await asyncio.sleep(3600)
            yield  # pragma: no cover - cancelled before yielding

    fake = _FakeRedis()
    fake.pubsub_obj = _HangingPubSub([])
    monkeypatch.setattr(demo_benchmark, "r", fake)

    try:
        await asyncio.wait_for(demo_benchmark.run_benchmark(), timeout=0.2)
    except asyncio.TimeoutError:
        pass
    else:  # pragma: no cover
        raise AssertionError("hanging benchmark must time out")

    assert fake.pubsub_obj.calls == ["unsubscribe", "aclose"]
    assert fake.closed is False
