"""Regression: the LLM listener must honour REDIS_HOST like its siblings.

Every other Redis client in the project is built from ``REDIS_HOST``
(analytics, audio in/out, POS, dashboard, health check), and
``src/main.py`` builds the vision loop's URL from it too, but
``handle_events`` used only ``REDIS_URL`` with a localhost default.
``docker-compose.yml`` sets ``REDIS_HOST=redis`` on the kiosk services
and never sets ``REDIS_URL``, so in Docker the LLM agent alone tried
localhost, never connected to Redis, and produced no pitch while
vision and audio kept running.

These tests are hermetic: a fake Redis client records the URL it was
built from and no live Redis, network, or API key is needed.
"""
import src.llm_client as llm_client
from src.llm_client import _default_redis_url, handle_events


class _FakePubSub:
    async def psubscribe(self, *patterns):
        self.patterns = patterns

    async def listen(self):
        return
        yield  # pragma: no cover - makes this an async generator


class _FakeRedis:
    def __init__(self):
        self.closed = False

    def pubsub(self):
        return _FakePubSub()

    async def aclose(self):
        self.closed = True


def test_default_url_uses_redis_host(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("REDIS_HOST", "redis")
    assert _default_redis_url() == "redis://redis:6379"


def test_default_url_prefers_redis_url(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://broker:6380/2")
    monkeypatch.setenv("REDIS_HOST", "redis")
    assert _default_redis_url() == "redis://broker:6380/2"


def test_default_url_defaults_to_localhost(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("REDIS_HOST", raising=False)
    assert _default_redis_url() == "redis://localhost:6379"


async def test_handle_events_builds_client_from_redis_host(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("REDIS_HOST", "redis")
    fake = _FakeRedis()
    seen = {}

    def _from_url(url):
        seen["url"] = url
        return fake

    monkeypatch.setattr(llm_client.redis, "from_url", _from_url)

    await handle_events()

    assert seen["url"] == "redis://redis:6379"
    assert fake.closed is True
