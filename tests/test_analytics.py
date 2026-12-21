"""Regression: the analytics funnel runs without a live Redis server.

The old version connected to a real Redis in ``asyncSetUp`` (and deleted
keys in ``asyncTearDown``), so ``pytest tests/`` in CI -- which has no
Redis service, despite the workflow comment claiming isolated mocks --
errored before the funnel logic was ever exercised. It also used the
shared ``data/analytics.db`` file, so a local run mutated real funnel
state.

These tests run the real ``process_analytics`` loop hermetically: a
fake Redis client delivers queued ``pmessage`` dicts and records the
conversion ``incr``, and ``DB_FILE`` is pointed at a ``tmp_path`` file.
No live Redis or shared database is needed.
"""
import json
import sqlite3

import src.analytics as analytics
from src.analytics import process_analytics


class _FakePubSub:
    def __init__(self, messages):
        self.messages = list(messages)
        self.patterns = ()

    async def psubscribe(self, *patterns):
        self.patterns = patterns

    async def listen(self):
        for message in self.messages:
            yield message


class _FakeRedis:
    def __init__(self, messages=()):
        self.pubsub_obj = _FakePubSub(messages)
        self.increments = []
        self.closed = False

    def pubsub(self):
        return self.pubsub_obj

    async def incr(self, key):
        self.increments.append(key)
        return len(self.increments)

    async def aclose(self):
        self.closed = True


def _hermetic(monkeypatch, tmp_path, messages):
    fake = _FakeRedis(messages)
    monkeypatch.setattr(
        analytics, "DB_FILE", str(tmp_path / "data" / "analytics.db")
    )
    # process_analytics builds its client via redis.asyncio.Redis.
    monkeypatch.setattr(analytics.redis, "Redis", lambda *a, **k: fake)
    return fake


def _funnel_row(db_file, session_id):
    conn = sqlite3.connect(db_file)
    try:
        return conn.execute(
            "SELECT status, node_id, strategy FROM funnel WHERE session_id=?",
            (session_id,),
        ).fetchone()
    finally:
        conn.close()


async def test_funnel_detection_records_approached(monkeypatch, tmp_path):
    payload = json.dumps(
        {"metadata": {"id": 100, "attributes": ["mock test attributes"]},
         "image_b64": "mock_img"}
    )
    fake = _hermetic(monkeypatch, tmp_path, [
        {"type": "psubscribe", "channel": b"CUSTOMER_DETECTED", "data": b""},
        # A malformed payload must be skipped, not kill the loop.
        {"type": "pmessage", "channel": b"CUSTOMER_DETECTED:kiosk_default",
         "data": b"\xff\xfe not json"},
        {"type": "pmessage", "channel": b"CUSTOMER_DETECTED:kiosk_default",
         "data": payload},
    ])

    await process_analytics()

    assert fake.pubsub_obj.patterns == analytics.FUNNEL_CHANNEL_PATTERNS
    row = _funnel_row(analytics.DB_FILE, 100)
    assert row is not None
    assert row[0] == "APPROACHED"
    assert row[1] == "kiosk_default"
    assert fake.increments == []
    assert fake.closed is True


async def test_funnel_conversion_advances_and_counts(monkeypatch, tmp_path):
    detection = json.dumps({"metadata": {"id": 100}, "image_b64": "mock_img"})
    conversion = json.dumps({"id": 100})
    fake = _hermetic(monkeypatch, tmp_path, [
        {"type": "pmessage", "channel": b"CUSTOMER_DETECTED:kiosk_default",
         "data": detection},
        {"type": "pmessage", "channel": b"CUSTOMER_CONVERTED:kiosk_default",
         "data": conversion},
    ])

    await process_analytics()

    row = _funnel_row(analytics.DB_FILE, 100)
    assert row is not None
    assert row[0] == "CONVERTED"
    assert fake.increments == ["metric:total_conversions"]
