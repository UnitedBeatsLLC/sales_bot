"""Regression: inventory writers must not store non-finite prices.

FastAPI parses the form strings ``nan``/``inf`` into floats without
error, and ``json.dump`` then writes bare ``NaN``/``Infinity`` into
``config/inventory.json``: strict JSON parsers reject the file, and
the LLM prompt (which dumps inventory verbatim) renders ``nan%``
discounts. Readers already degrade non-finite prices to 0; the hub
``/add_item`` and ``/add_promotion`` forms and the legacy dashboard
``POST /api/inventory`` must reject them at write time and leave the
shared config untouched.
"""
import base64
import json
import os
import sys

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

import hub.main
from hub.main import _validated_price, app
from src import dashboard


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def _patch_config_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(
        hub.main, "get_config_path", lambda filename: str(tmp_path / filename)
    )


def test_validated_price_keeps_finite_values():
    assert _validated_price(9.5, "price_usd") == 9.5
    assert _validated_price("12.50", "price_usd") == 12.50
    assert _validated_price(0, "price_usd") == 0.0
    assert _validated_price(100, "discount_percent", maximum=100.0) == 100.0


def test_validated_price_rejects_non_finite_and_negative():
    for bad in (float("nan"), float("inf"), float("-inf"), "nan", "inf", "1e999", -1, True, None, {"p": 1}):
        with pytest.raises(ValueError):
            _validated_price(bad, "price_usd")


def test_validated_price_caps_discount_at_100():
    with pytest.raises(ValueError):
        _validated_price(150, "discount_percent", maximum=100.0)


def test_add_item_rejects_nan_price_and_leaves_file_untouched(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    original = json.dumps({"store_name": "S", "items": [], "promotions": []})
    (tmp_path / "inventory.json").write_text(original)

    response = client.post(
        "/add_item",
        data={"product_name": "Bad Item", "price_usd": "nan", "usps": "One"},
    )

    assert response.status_code == 200
    assert (tmp_path / "inventory.json").read_text() == original
    assert "NaN" not in (tmp_path / "inventory.json").read_text()


def test_add_promotion_rejects_infinite_discount(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    original = json.dumps({"store_name": "S", "items": [], "promotions": []})
    (tmp_path / "inventory.json").write_text(original)

    response = client.post(
        "/add_promotion",
        data={
            "rule_name": "Bad Promo",
            "discount_percent": "inf",
            "trigger_type": "all_items",
            "threshold": "",
            "description": "",
        },
    )

    assert response.status_code == 200
    assert (tmp_path / "inventory.json").read_text() == original


async def test_dashboard_update_inventory_rejects_nan_price(tmp_path, monkeypatch):
    inv = tmp_path / "inventory.json"
    inv.write_text(json.dumps({"store_name": "S", "items": []}))
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(inv))
    payload = dashboard.InventoryUpdate(
        store_name="S",
        items=[dashboard.InventoryItem(product_name="W", price_usd=float("nan"), unique_selling_points=[])],
    )

    with pytest.raises(HTTPException) as excinfo:
        await dashboard.update_inventory(payload)

    assert excinfo.value.status_code == 422
    assert json.loads(inv.read_text()) == {"store_name": "S", "items": []}
