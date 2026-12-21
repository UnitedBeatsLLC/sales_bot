"""Regression: malformed prompt text cannot leak its repr into the pitch prompt.

``config/prompt_modifiers.json``, ``config/inventory.json``, and
detection packets arrive as decoded JSON, so a hand edit or a producer
can send a dict/list/number/bool where ``construct_system_prompt`` and
``format_multimodal_user_content`` expect framework, store, or guidance
text. The old f-string interpolation stringified those containers, so
the system prompt named e.g. ``{'role': 'x'}`` as the sales framework.
Only a non-empty string may supply that text; anything else keeps the
caller's fallback. Valid strings render exactly as before.
"""
from src.llm_client import construct_system_prompt, format_multimodal_user_content


def test_valid_prompt_text_renders_as_before():
    prompt = construct_system_prompt(
        {"store_name": "Apex Tech Boutique", "items": []},
        {"sales_framework": "Challenger Sales Framework"},
        bandit_insights={
            "recommended_framework": "Consultative Problem-Solver",
            "win_rate": 25.0,
            "guidance": "Prioritize value hooks.",
            "confidence_interval": "[10.0% - 40.0%]",
        },
    )
    assert "operating in Apex Tech Boutique." in prompt
    assert "Primary Framework: Consultative Problem-Solver" in prompt
    assert "- Execution Directive: Prioritize value hooks." in prompt
    assert "- Conversion 95% Confidence: [10.0% - 40.0%]" in prompt


def test_container_framework_falls_back_to_default():
    prompt = construct_system_prompt(
        {"store_name": "Apex Tech Boutique", "items": []},
        {"sales_framework": {"role": "x"}},
    )
    assert "Primary Framework: Pattern Interrupt Cold-Open" in prompt
    assert "'role'" not in prompt


def test_container_recommendation_does_not_override_framework():
    prompt = construct_system_prompt(
        {"store_name": "Apex Tech Boutique", "items": []},
        {"sales_framework": "Challenger Sales Framework"},
        bandit_insights={"recommended_framework": ["close"], "win_rate": 10.0},
    )
    assert "Primary Framework: Challenger Sales Framework" in prompt
    assert "['close']" not in prompt


def test_container_store_and_guidance_degrade():
    prompt = construct_system_prompt(
        {"store_name": ["Apex"], "items": []},
        {"sales_framework": "Challenger Sales Framework"},
        bandit_insights={
            "guidance": {"hook": "x"},
            "confidence_interval": 42,
        },
    )
    assert "operating in Store." in prompt
    assert "Execution Directive" not in prompt
    assert "Conversion 95% Confidence" not in prompt
    assert "'hook'" not in prompt


def test_multimodal_container_promo_text_is_omitted():
    packet = {"attributes": ["athletic runner"]}
    promos = [{"rule_name": {"rule": "x"}, "description": ["sale"], "discount_percent": 15}]
    text = format_multimodal_user_content(packet, matched_promos=promos)[0]["text"]
    assert "15.0% off" in text
    assert "'rule'" not in text
    assert "['sale']" not in text


def test_multimodal_container_framework_is_omitted():
    packet = {
        "attributes": ["athletic runner"],
        "bandit_insights": {"recommended_framework": {"role": "x"}},
    }
    text = format_multimodal_user_content(packet)[0]["text"]
    assert "Active Bandit Framework" not in text
    assert "'role'" not in text

    packet["bandit_insights"] = {"recommended_framework": "Challenger Sales Framework"}
    text = format_multimodal_user_content(packet)[0]["text"]
    assert "Active Bandit Framework: Challenger Sales Framework" in text
