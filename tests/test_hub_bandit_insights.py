"""Regression: simulate_detection bandit insights use percent values.

hub.ab_engine.get_framework_performance() already returns
conversion_rate / ci_lower / ci_upper as percents (0-100, e.g. 40.0),
matching the dashboard template (``{{ stats.conversion_rate }}%``).
The simulation path must not look up a non-existent ``win_rate`` key
or multiply the percent values by 100 again.
"""
from hub.main import _bandit_insights_for_framework
from src.llm_client import construct_system_prompt


def test_win_rate_comes_from_conversion_rate_percent():
    stats = {
        "Pattern Interrupt Cold-Open": {
            "conversion_rate": 40.0,
            "ci_lower": 20.5,
            "ci_upper": 59.5,
        }
    }
    insights = _bandit_insights_for_framework(stats, "Pattern Interrupt Cold-Open")
    assert insights["recommended_framework"] == "Pattern Interrupt Cold-Open"
    assert insights["win_rate"] == 40.0
    assert insights["confidence_interval"] == "[20.5% - 59.5%]"
    assert "40.0%" in insights["guidance"]


def test_missing_framework_defaults_to_zero_not_inflated():
    insights = _bandit_insights_for_framework({}, "Challenger Sales Framework")
    assert insights["win_rate"] == 0.0
    assert insights["confidence_interval"] == "[0.0% - 0.0%]"


def test_prompt_renders_percent_once():
    stats = {
        "Challenger Sales Framework": {
            "conversion_rate": 25.0,
            "ci_lower": 10.0,
            "ci_upper": 40.0,
        }
    }
    insights = _bandit_insights_for_framework(stats, "Challenger Sales Framework")
    prompt = construct_system_prompt(
        {"store_name": "Test Store", "items": []},
        {"sales_framework": "Pattern Interrupt Cold-Open"},
        bandit_insights=insights,
    )
    assert "Win Rate: 25.0%" in prompt
    assert "[10.0% - 40.0%]" in prompt
    assert "2500" not in prompt
