"""Regression: hub dashboard renders malformed inventory safely.

``hub/main.read_root`` passed hand-edited ``config/inventory.json``
entries straight to the template. A string ``unique_selling_points``
was iterated one bullet per character, and a ``nan``/``inf`` price
(Python's ``json`` accepts bare ``NaN``/``Infinity``) rendered as
``$nan`` / ``nan% OFF``. The legacy dashboard already degrades these
shapes (``src/dashboard._dashboard_price``/``_normalize_inventory``);
the hub display helpers must do the same without mutating config.
"""
import math

from hub.main import _display_items, _display_promotions


def test_string_usps_stay_one_selling_point():
    items = _display_items(
        [{"product_name": "Shoes", "price_usd": 10, "unique_selling_points": "lightweight"}]
    )
    assert items[0]["unique_selling_points"] == ["lightweight"]


def test_non_finite_and_junk_prices_degrade_to_zero():
    items = _display_items(
        [
            {"product_name": "A", "price_usd": float("nan"), "unique_selling_points": []},
            {"product_name": "B", "price_usd": float("inf"), "unique_selling_points": []},
            {"product_name": "C", "price_usd": "junk", "unique_selling_points": []},
            {"product_name": "D", "price_usd": True, "unique_selling_points": []},
            {"product_name": "E", "price_usd": "19.5", "unique_selling_points": []},
        ]
    )
    assert [item["price_usd"] for item in items] == [0.0, 0.0, 0.0, 0.0, 19.5]
    assert all(math.isfinite(item["price_usd"]) for item in items)


def test_malformed_items_are_dropped_and_config_not_mutated():
    raw = [
        "not-an-item",
        {"product_name": {"x": 1}, "price_usd": 5, "unique_selling_points": {"a": 1}},
        {"price_usd": 5, "unique_selling_points": [None, "  ", "grip"]},
    ]
    items = _display_items(raw)
    assert len(items) == 2
    assert items[0]["product_name"] == "Unknown"
    assert items[0]["unique_selling_points"] == []
    assert items[1]["product_name"] == "Unknown"
    assert items[1]["unique_selling_points"] == ["grip"]
    assert raw[1]["unique_selling_points"] == {"a": 1}
    assert _display_items("not-a-list") == []


def test_promotion_discount_is_finite_and_capped():
    promos = _display_promotions(
        [
            {"rule_name": "Sale", "discount_percent": float("nan")},
            {"rule_name": "Big", "discount_percent": 250},
            {"rule_name": "Neg", "discount_percent": -5},
            {"rule_name": "Ok", "discount_percent": "15"},
            "junk",
        ]
    )
    assert [promo["discount_percent"] for promo in promos] == [0.0, 100.0, 0.0, 15.0]
    assert _display_promotions(None) == []
