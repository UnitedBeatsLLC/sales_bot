"""Regression: legacy dashboard must survive a Redis outage.

``read_dashboard`` fetched ``live_inventory`` from Redis with no guard,
so a Redis ``ConnectionError`` crashed the page (HTTP 500) instead of
reaching the intended static-config fallback; a missing static file
crashed it the same way. ``_fetch_inventory`` must degrade cache ->
static config -> empty inventory, in that order.
"""
import json
import sys
import types

from src import dashboard


def _fake_redis_module(get_value=None, exc=None):
    module = types.ModuleType("redis")

    class FakeRedis:
        def __init__(self, *args, **kwargs):
            pass

        def get(self, key):
            if exc is not None:
                raise exc
            return get_value

    module.Redis = FakeRedis
    return module


def test_fetch_inventory_falls_back_when_redis_down(tmp_path, monkeypatch):
    inv = tmp_path / "inventory.json"
    inv.write_text(json.dumps({"store_name": "Fallback Store", "items": []}))
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(inv))
    monkeypatch.setitem(
        sys.modules, "redis", _fake_redis_module(exc=ConnectionError("down"))
    )

    data, label = dashboard._fetch_inventory()

    assert data["store_name"] == "Fallback Store"
    assert "Static Config" in label


def test_fetch_inventory_uses_live_cache(tmp_path, monkeypatch):
    payload = json.dumps({"store_name": "Live Store", "items": []}).encode("utf-8")
    monkeypatch.setitem(sys.modules, "redis", _fake_redis_module(get_value=payload))

    data, label = dashboard._fetch_inventory()

    assert data["store_name"] == "Live Store"
    assert "Live POS Cache" in label


def test_fetch_inventory_empty_when_cache_and_file_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(tmp_path / "nope.json"))
    monkeypatch.setitem(
        sys.modules, "redis", _fake_redis_module(exc=ConnectionError("down"))
    )

    data, label = dashboard._fetch_inventory()

    assert data == {"store_name": "", "items": []}


async def test_dashboard_renders_when_redis_down(tmp_path, monkeypatch):
    inv = tmp_path / "inventory.json"
    inv.write_text(
        json.dumps(
            {
                "store_name": "Fallback Store",
                "items": [
                    {
                        "product_name": "Widget",
                        "price_usd": 9.5,
                        "unique_selling_points": ["Shiny"],
                    }
                ],
            }
        )
    )
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(inv))
    monkeypatch.setattr(dashboard, "DB_FILE", str(tmp_path / "missing" / "analytics.db"))
    monkeypatch.setitem(
        sys.modules, "redis", _fake_redis_module(exc=ConnectionError("down"))
    )

    html = await dashboard.read_dashboard()

    assert "Fallback Store" in html
    assert "Widget" in html
