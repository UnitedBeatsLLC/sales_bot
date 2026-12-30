"""Regression: legacy dashboard inventory API must survive a bad config.

``GET /api/inventory`` opened ``config/inventory.json`` with no guard,
so a missing or corrupt file (fresh checkout, hand-edit typo) raised
out of the handler as an unhandled 500, while the dashboard page
itself already degraded to an empty inventory. The API now returns
the same normalized empty shape instead.
"""
import json

from src import dashboard


def test_read_static_inventory_returns_valid_file(tmp_path, monkeypatch):
    inv = tmp_path / "inventory.json"
    inv.write_text(
        json.dumps(
            {
                "store_name": "Apex Tech Boutique",
                "items": [{"product_name": "Widget", "price_usd": 9.5}],
            }
        )
    )
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(inv))

    data = dashboard._read_static_inventory()

    assert data["store_name"] == "Apex Tech Boutique"
    assert data["items"] == [{"product_name": "Widget", "price_usd": 9.5}]


def test_read_static_inventory_missing_file_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(tmp_path / "nope.json"))

    assert dashboard._read_static_inventory() == {"store_name": "", "items": []}


def test_read_static_inventory_corrupt_file_is_empty(tmp_path, monkeypatch):
    inv = tmp_path / "inventory.json"
    inv.write_text("{not json")
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(inv))

    assert dashboard._read_static_inventory() == {"store_name": "", "items": []}


def test_read_static_inventory_non_object_is_empty(tmp_path, monkeypatch):
    inv = tmp_path / "inventory.json"
    inv.write_text(json.dumps(["not", "an", "object"]))
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(inv))

    assert dashboard._read_static_inventory() == {"store_name": "", "items": []}


async def test_get_inventory_endpoint_survives_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(tmp_path / "nope.json"))

    data = await dashboard.get_inventory()

    assert data == {"store_name": "", "items": []}
