"""Regression: hub bandit insights must degrade non-finite stats to 0%.

``hub/main._bandit_insights_for_framework`` builds the confidence
interval as a formatted string, and ``src/llm_client`` inserts that
string verbatim into the sales prompt (only ``win_rate`` goes through
its own ``_safe_float``). A ``nan``/``inf`` conversion rate or CI bound
therefore rendered as ``nan%``/``inf%`` in the pitch prompt, a bool
rendered as ``1.0%``, and an int too large for ``float()`` raised
``OverflowError`` out of the helper. Malformed stats must become 0.0,
mirroring ``hub/ab_engine._safe_float``.
"""
import math

from hub.main import _bandit_insights_for_framework
from src.llm_client import construct_system_prompt

FW = "Pattern Interrupt Cold-Open"
INVENTORY = {"store_name": "Test Store", "items": []}
MODIFIERS = {"sales_framework": FW}


def test_non_finite_stats_degrade_to_zero():
    for bad in (float("nan"), float("inf"), float("-inf"), "nan", "inf"):
        stats = {FW: {"conversion_rate": bad, "ci_lower": bad, "ci_upper": bad}}
        insights = _bandit_insights_for_framework(stats, FW)
        assert insights["win_rate"] == 0.0
        assert insights["confidence_interval"] == "[0.0% - 0.0%]"
        assert "nan" not in insights["guidance"]
        assert "inf" not in insights["guidance"]


def test_bool_and_overflow_stats_degrade_to_zero():
    stats = {FW: {"conversion_rate": True, "ci_lower": 10**400, "ci_upper": None}}
    insights = _bandit_insights_for_framework(stats, FW)
    assert insights["win_rate"] == 0.0
    assert insights["confidence_interval"] == "[0.0% - 0.0%]"


def test_finite_stats_pass_through_unchanged():
    stats = {FW: {"conversion_rate": "40.5", "ci_lower": 20.5, "ci_upper": 59.5}}
    insights = _bandit_insights_for_framework(stats, FW)
    assert insights["win_rate"] == 40.5
    assert insights["confidence_interval"] == "[20.5% - 59.5%]"
    assert math.isfinite(insights["win_rate"])


def test_prompt_has_no_non_finite_percent():
    stats = {FW: {"conversion_rate": float("nan"), "ci_lower": float("inf"), "ci_upper": 50.0}}
    insights = _bandit_insights_for_framework(stats, FW)
    prompt = construct_system_prompt(INVENTORY, MODIFIERS, bandit_insights=insights)
    assert "Win Rate: 0.0%" in prompt
    assert "[0.0% - 50.0%]" in prompt
    assert "nan%" not in prompt
    assert "inf%" not in prompt
