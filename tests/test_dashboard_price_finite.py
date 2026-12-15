"""Regression: legacy dashboard must not render $nan/$inf as a price.

``read_dashboard`` priced items with a bare ``float()``, which passes
non-finite values through: a live POS payload or hand-edited config
holding ``nan``/``inf`` (Python's ``json`` accepts bare
``NaN``/``Infinity``, and ``float("inf")`` succeeds) rendered as
``$nan``/``$inf`` on the page. Malformed prices already degraded to
$0.00 (see ``test_dashboard_inventory_shape``); non-finite prices must
do the same, mirroring ``src/pos_client._item_price``.
"""
import json
import sys
import types

from src import dashboard


def _fake_redis_module(get_value=None):
    module = types.ModuleType("redis")

    class FakeRedis:
        def __init__(self, *args, **kwargs):
            pass

        def get(self, key):
            return get_value

    module.Redis = FakeRedis
    return module


def test_dashboard_price_keeps_finite_values():
    assert dashboard._dashboard_price(9.5) == 9.5
    assert dashboard._dashboard_price("12.50") == 12.50
    assert dashboard._dashboard_price(0) == 0.0


def test_dashboard_price_degrades_non_finite_values():
    assert dashboard._dashboard_price(float("nan")) == 0.0
    assert dashboard._dashboard_price(float("inf")) == 0.0
    assert dashboard._dashboard_price(float("-inf")) == 0.0
    assert dashboard._dashboard_price("nan") == 0.0
    assert dashboard._dashboard_price("inf") == 0.0
    assert dashboard._dashboard_price("1e999") == 0.0


def test_dashboard_price_degrades_malformed_values():
    assert dashboard._dashboard_price("not-a-price") == 0.0
    assert dashboard._dashboard_price(None) == 0.0
    assert dashboard._dashboard_price(True) == 0.0
    assert dashboard._dashboard_price({"price": 1}) == 0.0
    assert dashboard._dashboard_price([9.5]) == 0.0


async def test_dashboard_renders_non_finite_price_as_zero(tmp_path, monkeypatch):
    payload = json.dumps(
        {
            "store_name": "Live Store",
            "items": [
                {"product_name": "Widget", "price_usd": float("nan")},
                {"product_name": "Gadget", "price_usd": "inf"},
            ],
        }
    ).encode()
    monkeypatch.setattr(dashboard, "DB_FILE", str(tmp_path / "missing" / "analytics.db"))
    monkeypatch.setitem(sys.modules, "redis", _fake_redis_module(get_value=payload))

    html = await dashboard.read_dashboard()

    assert "Widget" in html
    assert "Gadget" in html
    assert "$0.00" in html
    assert "$nan" not in html
    assert "$inf" not in html
