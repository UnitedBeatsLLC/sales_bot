"""Regression: legacy dashboard must survive a malformed inventory shape.

``_fetch_inventory`` promises that a corrupt live-cache payload must not
take the page down. Valid JSON with the wrong shape (a list, or a dict
whose ``items`` is not a list of item dicts) used to pass that guard and
then crash ``read_dashboard`` at ``inventory_data.get(...)`` or at the
per-item ``item.get(...)`` / ``price:.2f`` rendering. Malformed shapes
must degrade cache -> static config -> empty inventory, and a malformed
price must render as $0.00 rather than raising.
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


def test_non_dict_live_payload_falls_back_to_static(tmp_path, monkeypatch):
    inv = tmp_path / "inventory.json"
    inv.write_text(json.dumps({"store_name": "Fallback Store", "items": []}))
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(inv))
    monkeypatch.setitem(
        sys.modules, "redis", _fake_redis_module(get_value=b'["not", "a", "dict"]')
    )

    data, label = dashboard._fetch_inventory()

    assert data["store_name"] == "Fallback Store"
    assert "Static Config" in label


def test_dict_with_non_list_items_is_normalized_to_empty(tmp_path, monkeypatch):
    payload = json.dumps({"store_name": "Live Store", "items": "oops"}).encode()
    monkeypatch.setitem(sys.modules, "redis", _fake_redis_module(get_value=payload))

    data, label = dashboard._fetch_inventory()

    assert data == {"store_name": "Live Store", "items": []}
    assert "Live POS Cache" in label


def test_non_dict_items_are_dropped_valid_items_kept(tmp_path, monkeypatch):
    payload = json.dumps(
        {
            "store_name": "Live Store",
            "items": ["oops", {"product_name": "Widget", "price_usd": 9.5}],
        }
    ).encode()
    monkeypatch.setitem(sys.modules, "redis", _fake_redis_module(get_value=payload))

    data, _label = dashboard._fetch_inventory()

    assert data["items"] == [{"product_name": "Widget", "price_usd": 9.5}]


async def test_dashboard_renders_with_malformed_price(tmp_path, monkeypatch):
    payload = json.dumps(
        {
            "store_name": "Live Store",
            "items": [
                {
                    "product_name": "Widget",
                    "price_usd": "not-a-price",
                    "unique_selling_points": "Shiny",
                }
            ],
        }
    ).encode()
    monkeypatch.setattr(dashboard, "DB_FILE", str(tmp_path / "missing" / "analytics.db"))
    monkeypatch.setitem(sys.modules, "redis", _fake_redis_module(get_value=payload))

    html = await dashboard.read_dashboard()

    assert "Widget" in html
    assert "$0.00" in html
    assert "Shiny" in html
