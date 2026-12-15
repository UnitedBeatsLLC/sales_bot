"""Regression: malformed POS prices/stock degrade instead of raising or leaking."""
from src.pos_client import build_dynamic_inventory


def _inventory(price):
    return {
        "store_name": "Test",
        "items": [
            {"product_name": "A", "price_usd": price, "unique_selling_points": ["usp-a"]},
            {"product_name": "B", "price_usd": 100.0, "unique_selling_points": ["usp-b"]},
        ],
    }


def test_non_finite_prices_are_skipped_not_published():
    for bad in ("nan", "inf", "-inf", float("nan"), float("inf")):
        out = build_dynamic_inventory(_inventory(bad), stock_levels=[50, 50])
        assert [item["product_name"] for item in out["items"]] == ["B"]
        assert out["items"][0]["price_usd"] == 100.0


def test_numeric_string_price_still_prices():
    out = build_dynamic_inventory(_inventory("80"), stock_levels=[50, 50])
    assert out["items"][0]["price_usd"] == 80.0


def test_malformed_stock_levels_fall_back_without_raising():
    # A non-sequence stock_levels and a dict missing the item index both
    # used to raise out of build_dynamic_inventory for every item.
    for bad_stock in (42, {1: 7}, "x"):
        out = build_dynamic_inventory(_inventory(100.0), stock_levels=bad_stock)
        assert [item["product_name"] for item in out["items"]] == ["A", "B"]
        for item in out["items"]:
            assert 1 <= item["stock_level"] <= 100


def test_stock_list_still_drives_pricing():
    out = build_dynamic_inventory(_inventory(100.0), stock_levels=[90, 2])
    assert out["items"][0]["price_usd"] == 85.0
    assert out["items"][1]["price_usd"] == 110.0
