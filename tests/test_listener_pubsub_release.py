"""Regression: every long-lived Redis listener must release its pub/sub.

``src/llm_client.handle_events`` already releases via
``_release_pubsub`` (see tests/test_llm_listener_release.py), but the
sibling loops in ``src/audio_input.py``, ``src/audio_output.py``, and
``src/analytics.py`` only closed their client on exit. Closing a
client does not return the pub/sub's pooled connection, so each
stopped or restarted loop leaked one Redis connection. Each loop
must unsubscribe then close its pub/sub on every exit, before closing
its client, and a release failure must not fail shutdown.
"""
import json

from src import analytics, audio_input, audio_output


class _FakePubSub:
    def __init__(self, messages, fail_release=False):
        self.messages = list(messages)
        self.calls = []
        self.subscribed = ()
        self.patterns = ()
        self.fail_release = fail_release

    async def subscribe(self, *channels):
        self.subscribed = channels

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
        self.published = []
        self.closed = False

    def pubsub(self):
        return self.pubsub_obj

    async def publish(self, channel, data):
        self.published.append((channel, data))

    async def aclose(self):
        self.closed = True


async def test_audio_input_releases_pubsub_on_exit(monkeypatch):
    fake = _FakeRedis(
        [{"type": "message", "data": json.dumps({"id": 3, "text": "hello"})}]
    )
    monkeypatch.setattr(audio_input, "r", fake)

    await audio_input.process_audio_input()

    assert fake.published and fake.published[0][0].startswith("CUSTOMER_REPLY")
    assert fake.pubsub_obj.calls == ["unsubscribe", "aclose"]
    assert fake.closed is True


async def test_audio_output_releases_pubsub_on_exit(monkeypatch):
    fake = _FakeRedis([{"type": "message", "data": b"check out these runners"}])
    monkeypatch.setattr(audio_output, "r", fake)

    await audio_output.process_audio_chunks()

    assert fake.pubsub_obj.calls == ["unsubscribe", "aclose"]
    assert fake.closed is True


async def test_audio_output_release_failure_still_closes_client(monkeypatch):
    fake = _FakeRedis(
        [{"type": "message", "data": b"still spoken"}], fail_release=True
    )
    monkeypatch.setattr(audio_output, "r", fake)

    await audio_output.process_audio_chunks()

    assert fake.pubsub_obj.calls == ["unsubscribe", "aclose"]
    assert fake.closed is True


async def test_analytics_releases_pubsub_on_exit(tmp_path, monkeypatch):
    monkeypatch.setattr(analytics, "DB_FILE", str(tmp_path / "data" / "analytics.db"))
    fake = _FakeRedis(
        [
            {
                "type": "pmessage",
                "channel": b"CUSTOMER_DETECTED:kiosk_default",
                "data": json.dumps({"id": 7}),
            }
        ]
    )
    monkeypatch.setattr(analytics.redis, "Redis", lambda **kwargs: fake)

    await analytics.process_analytics()

    assert fake.pubsub_obj.calls == ["unsubscribe", "aclose"]
    assert fake.closed is True
