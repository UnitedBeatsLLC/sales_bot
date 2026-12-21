"""Regression: system prompt must not render non-finite inventory values.

``construct_system_prompt`` dumped inventory items and promotions
verbatim, so a hand-edited ``config/inventory.json`` holding bare
``NaN``/``Infinity`` (which Python's ``json`` accepts on load) put
``NaN`` prices/discounts into the LLM system prompt, and an over-range
discount told it to announce more than 100% off. The multimodal and
spoken paths already degrade/clamp those values. Valid inventory
renders unchanged and the stored inventory is not mutated.
"""
import math
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

from src.llm_client import (
    _prompt_json_safe,
    construct_system_prompt,
)


def test_prompt_json_safe_keeps_finite_values():
    value = {"items": [{"price_usd": 50, "tags": ["new", 1.5]}]}
    assert _prompt_json_safe(value) == value


def test_prompt_json_safe_degrades_non_finite_nested_values():
    value = {"price_usd": float("nan"), "nested": [float("inf"), {"x": float("-inf")}]}
    assert _prompt_json_safe(value) == {"price_usd": 0.0, "nested": [0.0, {"x": 0.0}]}


def test_system_prompt_never_renders_non_finite_price_or_discount():
    inventory = {
        "store_name": "Test Store",
        "items": [{"product_name": "Test Item", "price_usd": float("nan")}],
        "promotions": [{"rule_name": "Broken Promo", "discount_percent": float("inf")}],
    }
    prompt = construct_system_prompt(inventory, {"sales_framework": "Test Framework"})
    assert "Test Item" in prompt
    assert "Broken Promo" in prompt
    assert "NaN" not in prompt and "Infinity" not in prompt
    assert '"price_usd": 0.0' in prompt
    assert '"discount_percent": 0.0' in prompt
    # The caller's inventory is not mutated by sanitizing the dump.
    assert math.isnan(inventory["items"][0]["price_usd"])
    assert math.isinf(inventory["promotions"][0]["discount_percent"])


def test_system_prompt_clamps_over_range_discount_and_keeps_valid_values():
    inventory = {
        "store_name": "Test Store",
        "items": [{"product_name": "Test Item", "price_usd": 50}],
        "promotions": [{"rule_name": "Summer Promo", "discount_percent": 250}],
    }
    prompt = construct_system_prompt(inventory, {"sales_framework": "Test Framework"})
    assert '"price_usd": 50' in prompt
    assert '"discount_percent": 100.0' in prompt
    assert "250" not in prompt
    assert inventory["promotions"][0]["discount_percent"] == 250
