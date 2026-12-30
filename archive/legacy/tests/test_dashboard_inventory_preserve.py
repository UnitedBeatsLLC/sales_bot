"""Regression: legacy dashboard inventory save must not wipe shared keys.

``POST /api/inventory`` in ``src/dashboard.py`` wrote only the pydantic
model's ``store_name``/``items`` to ``config/inventory.json``. That same
file carries ``promotions`` (written by the hub, read by
``src/llm_client.match_promotions``), so one legacy save silently
deleted every promotion. The payload builder now preserves unrelated
keys from the existing file, mirroring the hub writers.
"""
import json

from src import dashboard


def _update(store="New Store", items=None):
    return dashboard.InventoryUpdate(
        store_name=store,
        items=items
        if items is not None
        else [
            dashboard.InventoryItem(
                product_name="Widget",
                price_usd=9.5,
                unique_selling_points=["Shiny"],
            )
        ],
    )


def test_update_payload_preserves_promotions_and_other_keys():
    existing = {
        "store_name": "Old Store",
        "items": [{"product_name": "Old", "price_usd": 1.0}],
        "promotions": [
            {
                "rule_name": "Rainy Day",
                "discount_percent": 15,
                "trigger_type": "weather_or_apparel",
            }
        ],
        "owner_note": "keep me",
    }

    payload = dashboard._inventory_update_payload(_update(), existing)

    assert payload["store_name"] == "New Store"
    assert payload["items"] == [
        {
            "product_name": "Widget",
            "price_usd": 9.5,
            "unique_selling_points": ["Shiny"],
        }
    ]
    assert payload["promotions"] == existing["promotions"]
    assert payload["owner_note"] == "keep me"
    # The caller's dict is not mutated.
    assert existing["store_name"] == "Old Store"


def test_update_payload_without_existing_config():
    payload = dashboard._inventory_update_payload(_update(), None)

    assert payload["store_name"] == "New Store"
    assert len(payload["items"]) == 1
    assert "promotions" not in payload


async def test_update_inventory_endpoint_preserves_promotions(tmp_path, monkeypatch):
    inv = tmp_path / "inventory.json"
    inv.write_text(
        json.dumps(
            {
                "store_name": "Old Store",
                "items": [],
                "promotions": [{"rule_name": "Rainy Day", "discount_percent": 15}],
            }
        )
    )
    monkeypatch.setattr(dashboard, "INVENTORY_FILE", str(inv))

    result = await dashboard.update_inventory(_update())

    assert result["status"] == "success"
    saved = json.loads(inv.read_text())
    assert saved["store_name"] == "New Store"
    assert saved["promotions"] == [
        {"rule_name": "Rainy Day", "discount_percent": 15}
    ]
    assert saved["items"][0]["product_name"] == "Widget"
