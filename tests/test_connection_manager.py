import pytest

from hub.main import ConnectionManager


class _FakeWebSocket:
    def __init__(self, fail=False):
        self.fail = fail
        self.sent = []

    async def send_json(self, message):
        if self.fail:
            raise RuntimeError("client disconnected")
        self.sent.append(message)


@pytest.mark.asyncio
async def test_broadcast_prunes_dead_client_and_still_reaches_live_client():
    manager = ConnectionManager()
    dead = _FakeWebSocket(fail=True)
    live = _FakeWebSocket()
    manager.active_connections = [dead, live]

    # Must not raise: a dead dashboard client cannot fail the request
    # that produced the event (regression for POST /api/log_interaction).
    await manager.broadcast({"event": "NEW_INTERACTION", "data": {"id": 1}})

    assert live.sent == [{"event": "NEW_INTERACTION", "data": {"id": 1}}]
    assert dead not in manager.active_connections
    assert live in manager.active_connections


@pytest.mark.asyncio
async def test_broadcast_with_no_clients_is_a_noop():
    manager = ConnectionManager()

    await manager.broadcast({"event": "NEW_INTERACTION", "data": {}})

    assert manager.active_connections == []
