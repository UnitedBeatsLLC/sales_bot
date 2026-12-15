"""Regression: bandit insights must not kill the sales prompt.

``process_vlm_stream`` passes packet ``bandit_insights`` straight into
``construct_system_prompt``, and ``simulate_detection`` builds those
insights from framework stats. A string or malformed win rate (or a
non-dict insights value) must degrade to 0.0% / no insights instead of
raising out of prompt building and losing the whole pitch.
"""
from hub.main import _bandit_insights_for_framework
from src.llm_client import construct_system_prompt

INVENTORY = {"store_name": "Test Store", "items": []}
MODIFIERS = {"sales_framework": "Pattern Interrupt Cold-Open"}


def test_string_win_rate_renders_as_percent():
    prompt = construct_system_prompt(
        INVENTORY, MODIFIERS, bandit_insights={"win_rate": "25"}
    )
    assert "Win Rate: 25.0%" in prompt
    assert "Test Store" in prompt


def test_malformed_win_rate_degrades_to_zero():
    prompt = construct_system_prompt(
        INVENTORY, MODIFIERS, bandit_insights={"win_rate": "not-a-number"}
    )
    assert "Win Rate: 0.0%" in prompt


def test_none_win_rate_degrades_to_zero():
    prompt = construct_system_prompt(
        INVENTORY, MODIFIERS, bandit_insights={"win_rate": None}
    )
    assert "Win Rate: 0.0%" in prompt


def test_non_dict_bandit_insights_is_ignored():
    for bad in ("Pattern Interrupt Cold-Open", ["win_rate"], 42):
        prompt = construct_system_prompt(INVENTORY, MODIFIERS, bandit_insights=bad)
        assert "Primary Framework: Pattern Interrupt Cold-Open" in prompt
        assert "Win Rate" not in prompt


def test_hub_insights_survive_malformed_stats():
    stats = {
        "Challenger Sales Framework": {
            "conversion_rate": "40.5",
            "ci_lower": "bad",
            "ci_upper": None,
        }
    }
    insights = _bandit_insights_for_framework(stats, "Challenger Sales Framework")
    assert insights["win_rate"] == 40.5
    assert insights["confidence_interval"] == "[0.0% - 0.0%]"
    prompt = construct_system_prompt(INVENTORY, MODIFIERS, bandit_insights=insights)
    assert "Win Rate: 40.5%" in prompt
