"""Regression: one malformed inventory item must not stop POS pricing.

``build_dynamic_inventory`` indexed ``base_inventory["items"]`` and
``item["price_usd"]`` directly and did ``list(item.get("unique_selling
_points", []))``, so a non-dict inventory, a bad item, or a string USP
in a hand-edited ``config/inventory.json`` raised (or split the USP
into characters) and the ``live_inventory`` publish never happened for
any item. Malformed entries must degrade or be skipped, mirroring the
dashboard ``_normalize_inventory`` and LLM ``_packet_attributes``
guards, while valid items keep their exact dynamic pricing.
"""
from src.pos_client import build_dynamic_inventory


def test_valid_items_keep_dynamic_pricing():
    out = build_dynamic_inventory(
        {
            "store_name": "Test",
            "items": [
                {"product_name": "A", "price_usd": 100.0, "unique_selling_points": ["usp-a"]},
                {"product_name": "B", "price_usd": "50", "unique_selling_points": ["usp-b"]},
            ],
        },
        stock_levels=[90, 50],
    )
    assert out["store_name"] == "Test"
    assert out["items"][0]["price_usd"] == 85.0
    assert out["items"][1]["price_usd"] == 50.0


def test_non_dict_inventory_yields_empty_inventory():
    assert build_dynamic_inventory(None) == {"store_name": "", "items": []}
    assert build_dynamic_inventory(["not", "a", "dict"]) == {"store_name": "", "items": []}
    assert build_dynamic_inventory({"store_name": "Test", "items": "nope"}) == {
        "store_name": "Test",
        "items": [],
    }


def test_malformed_items_are_skipped_not_fatal():
    out = build_dynamic_inventory(
        {
            "store_name": "Test",
            "items": [
                "not-a-dict",
                {"product_name": "NoPrice"},
                {"product_name": "BadPrice", "price_usd": "free"},
                {"product_name": "Good", "price_usd": 20.0, "unique_selling_points": ["usp"]},
            ],
        },
        stock_levels=[10, 10, 10, 10],
    )
    assert [item["product_name"] for item in out["items"]] == ["Good"]
    assert out["items"][0]["price_usd"] == 20.0


def test_string_usp_stays_one_point():
    out = build_dynamic_inventory(
        {
            "store_name": "Test",
            "items": [
                {
                    "product_name": "A",
                    "price_usd": 10.0,
                    "unique_selling_points": "one selling point",
                }
            ],
        },
        stock_levels=[50],
    )
    assert out["items"][0]["unique_selling_points"] == ["one selling point"]


def test_short_or_bad_stock_levels_fall_back():
    out = build_dynamic_inventory(
        {
            "store_name": "Test",
            "items": [
                {"product_name": "A", "price_usd": 10.0, "unique_selling_points": []},
                {"product_name": "B", "price_usd": 10.0, "unique_selling_points": []},
            ],
        },
        stock_levels=["bad"],
    )
    assert len(out["items"]) == 2
    assert all(1 <= item["stock_level"] <= 100 for item in out["items"])
