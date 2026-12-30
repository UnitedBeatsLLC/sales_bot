"""Regression: the POS dynamic-pricing loop runs without a live Redis.

The old version connected to a real Redis in ``asyncSetUp`` (and deleted
keys in ``asyncTearDown``), so ``pytest tests/`` in CI -- which has no
Redis service -- errored before the pricing logic was ever exercised,
mirroring the analytics/pipeline tests before their hermetic rewrites.

These tests run the real ``mock_pos_system`` loop hermetically: a fake
Redis client records ``live_inventory`` writes, and ``INVENTORY_FILE``
is pointed at a ``tmp_path`` inventory. No live Redis is needed.
"""
import asyncio
import json

import fakeredis.aioredis

import src.pos_client as pos_client
from src.pos_client import mock_pos_system


class _FakeRedis(fakeredis.aioredis.FakeRedis):
    """A real fakeredis client (full protocol behavior, in-process),
    instrumented only to record that the POS loop closed it.

    This replaced a hand-rolled stub on Dec 29, 2026: the stub stored
    strings in a dict, so serialization/typing bugs in what the loop
    publishes could not surface. fakeredis speaks the actual Redis
    protocol, so the suite no longer needs a live server for this
    either (the Dec 2026 approved fix for the chronically
    environment-failing pricing tests).
    """

    def __init__(self):
        super().__init__()
        self.closed = False

    async def aclose(self):
        self.closed = True
        await super().aclose()


def _hermetic(monkeypatch, tmp_path, inventory=None):
    fake = _FakeRedis()
    inventory_file = tmp_path / "inventory.json"
    if inventory is not None:
        inventory_file.write_text(json.dumps(inventory))
    monkeypatch.setattr(pos_client, "r", fake)
    monkeypatch.setattr(pos_client, "INVENTORY_FILE", str(inventory_file))
    return fake


async def _wait_for_first_write(fake):
    for _ in range(100):
        if await fake.get("live_inventory") is not None:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("POS loop never published live_inventory")


async def _stop(task):
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


async def test_dynamic_pricing_publishes_live_inventory(monkeypatch, tmp_path):
    fake = _hermetic(monkeypatch, tmp_path, {
        "store_name": "Test Store",
        "items": [
            {"product_name": "SonicStride", "price_usd": 100.0,
             "unique_selling_points": ["lightweight"]},
        ],
    })

    task = asyncio.create_task(mock_pos_system())
    try:
        await _wait_for_first_write(fake)
    finally:
        await _stop(task)

    inventory = json.loads(await fake.get("live_inventory"))
    assert inventory["store_name"] == "Test Store"
    assert len(inventory["items"]) == 1
    first_item = inventory["items"][0]
    assert first_item["product_name"] == "SonicStride"
    assert 1 <= first_item["stock_level"] <= 100
    assert first_item["price_usd"] in (85.0, 100.0, 110.0)
    assert "lightweight" in first_item["unique_selling_points"]
    assert fake.closed is True


async def test_missing_inventory_publishes_nothing_and_survives(monkeypatch, tmp_path):
    fake = _hermetic(monkeypatch, tmp_path, inventory=None)

    task = asyncio.create_task(mock_pos_system())
    try:
        await asyncio.sleep(0.1)
        assert not task.done()
        assert await fake.get("live_inventory") is None
    finally:
        await _stop(task)

    assert fake.closed is True
