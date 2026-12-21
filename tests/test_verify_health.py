"""Regression: the health check closes its Redis client on every path.

``verify_health.py`` is the deployment gate (it exits 1 when Redis is
down). It only closed the client on the success path, so a failed or
timed-out ping left the pooled connection open. In the one-shot script
that only leaked until process exit, but ``check_redis`` is importable
and the close must not depend on the ping succeeding; a close failure
must also not turn a healthy check into a failed one.

These tests are hermetic: a fake Redis client records ``aclose`` and no
live Redis, network, or API key is needed.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import verify_health


class _FakeRedis:
    def __init__(self, ping_error=None, close_error=None):
        self.ping_error = ping_error
        self.close_error = close_error
        self.closed = False

    async def ping(self):
        if self.ping_error is not None:
            raise self.ping_error
        return True

    async def aclose(self):
        self.closed = True
        if self.close_error is not None:
            raise self.close_error


def _install_fake(monkeypatch, fake):
    monkeypatch.setattr(verify_health.redis, "Redis", lambda **kwargs: fake)


async def test_check_redis_success_closes_client(monkeypatch):
    fake = _FakeRedis()
    _install_fake(monkeypatch, fake)

    assert await verify_health.check_redis() is True
    assert fake.closed is True


async def test_check_redis_failure_still_closes_client(monkeypatch):
    fake = _FakeRedis(ping_error=ConnectionError("redis down"))
    _install_fake(monkeypatch, fake)

    assert await verify_health.check_redis() is False
    assert fake.closed is True


async def test_check_redis_close_failure_keeps_result(monkeypatch):
    fake = _FakeRedis(close_error=RuntimeError("close failed"))
    _install_fake(monkeypatch, fake)

    assert await verify_health.check_redis() is True
    assert fake.closed is True
