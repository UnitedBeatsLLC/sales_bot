"""Regression: promo discounts must not render as nan%/inf% or over 100%.

Promotions are read from the hand-editable ``config/inventory.json``
(Python's ``json`` accepts bare ``NaN``/``Infinity`` there), so the hub
writer's validation does not cover every value that reaches the LLM.
Rendering ``discount_percent`` raw put ``nan%`` into the multimodal
prompt and into the spoken fallback pitch (which is chunked straight
to TTS). Valid discounts keep their existing ``25.0% off`` rendering.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

from src.llm_client import (
    _promo_discount_percent,
    format_multimodal_user_content,
    generate_sales_response,
)


def test_valid_discounts_pass_through():
    assert _promo_discount_percent({"discount_percent": 25.0}) == 25.0
    assert _promo_discount_percent({"discount_percent": "15.5"}) == 15.5
    assert _promo_discount_percent({"discount_percent": 0}) == 0.0


def test_malformed_discounts_degrade_to_zero():
    for bad in (float("nan"), float("inf"), float("-inf"), "nan", "inf", "abc", True, None, [10], {"x": 1}):
        assert _promo_discount_percent({"discount_percent": bad}) == 0.0
    assert _promo_discount_percent({}) == 0.0
    assert _promo_discount_percent("not-a-promo") == 0.0


def test_discounts_are_clamped_to_percent_range():
    assert _promo_discount_percent({"discount_percent": 250}) == 100.0
    assert _promo_discount_percent({"discount_percent": -5}) == 0.0


def test_multimodal_prompt_never_renders_non_finite_discount():
    packet = {"attributes": ["blue coat"], "proximity": "close"}
    promos = [{"rule_name": "Broken Promo", "discount_percent": float("nan"), "description": "sale"}]
    text = format_multimodal_user_content(packet, matched_promos=promos)[0]["text"]
    assert "Broken Promo: 0.0% off" in text
    assert "nan%" not in text.lower() and "inf%" not in text.lower()


@pytest.mark.asyncio
async def test_spoken_fallback_never_announces_non_finite_discount(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(
        "src.llm_client.get_system_config", lambda: (None, "True")
    )
    packet = {
        "attributes": ["navy blue windbreaker"],
        "matched_promos": [{"rule_name": "Broken Promo", "discount_percent": float("inf")}],
    }
    response = await generate_sales_response("Mock prompt", packet)
    assert "Broken Promo" in response
    assert "0.0% off" in response
    assert "nan" not in response.lower() and "inf%" not in response.lower()
