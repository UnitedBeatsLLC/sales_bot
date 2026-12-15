"""Regression: dynamic pricing must not mutate base inventory USPs."""
import copy

from src.pos_client import build_dynamic_inventory

BASE = {
    "store_name": "Test",
    "items": [
        {"product_name": "A", "price_usd": 100.0, "unique_selling_points": ["usp-a"]},
        {"product_name": "B", "price_usd": 100.0, "unique_selling_points": ["usp-b"]},
        {"product_name": "C", "price_usd": 100.0, "unique_selling_points": ["usp-c"]},
    ],
}


def test_no_mutation_across_cycles():
    base = copy.deepcopy(BASE)
    for _ in range(3):
        out = build_dynamic_inventory(base, stock_levels=[90, 2, 50])
        assert out["items"][0]["price_usd"] == 85.0
        assert out["items"][1]["price_usd"] == 110.0
        assert out["items"][2]["price_usd"] == 100.0
    assert base == BASE
    assert out["items"][0]["unique_selling_points"].count("MANAGER'S SPECIAL: 15% OFF today only to clear inventory!") == 1
