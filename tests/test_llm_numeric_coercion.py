"""Regression: malformed numeric packet fields must not garble the pitch.

``src/llm_client._safe_float`` coerced with a bare ``float()``, so a
non-finite or boolean dwell/distance/win-rate passed straight through:
``dwell_time_s=inf`` forced the Deep Evaluator / CRITICAL_SCARCITY
branches, ``win_rate=nan`` rendered ``nan%`` into the system prompt,
and a junk ``temperature`` was handed to the OpenAI call, which raised
and silently lost the API path to the fallback. Mirrors the finite /
bool guards in ``hub/ab_engine._safe_float`` and ``src/vision.py``.
"""
from src.llm_client import (
    _packet_temperature,
    _safe_float,
    construct_system_prompt,
    derive_customer_persona,
    derive_scarcity_and_urgency,
)


def test_safe_float_rejects_non_finite_and_bool():
    assert _safe_float(float("inf"), default=0.0) == 0.0
    assert _safe_float(float("-inf"), default=1.8) == 1.8
    assert _safe_float(float("nan"), default=0.0) == 0.0
    assert _safe_float("nan", default=0.0) == 0.0
    assert _safe_float("inf", default=2.0) == 2.0
    assert _safe_float(True, default=0.0) == 0.0
    assert _safe_float(False, default=1.8) == 1.8
    assert _safe_float(None, default=0.0) == 0.0
    assert _safe_float("soon", default=0.0) == 0.0


def test_safe_float_accepts_numeric_and_numeric_string():
    assert _safe_float(3.5) == 3.5
    assert _safe_float("2.5") == 2.5
    assert _safe_float(0) == 0.0


def test_non_finite_dwell_does_not_force_deep_persona_or_critical():
    persona = derive_customer_persona(
        {"attributes": [], "dwell_time_s": float("inf")}
    )
    assert persona["persona"] == "Spontaneous Shopper"
    level, _ = derive_scarcity_and_urgency(
        {
            "dwell_time_s": float("inf"),
            "distance_m": float("nan"),
            "proximity": "close",
        }
    )
    # Distance falls back to 1.8 (mid), dwell to 0: no CRITICAL/HIGH.
    assert level in ("MODERATE_URGENCY", "MILD_SCARCITY", "STANDARD")


def test_non_finite_win_rate_renders_default_not_nan():
    prompt = construct_system_prompt(
        {"store_name": "S", "items": []},
        {"sales_framework": "F"},
        bandit_insights={"win_rate": float("nan")},
    )
    assert "nan%" not in prompt.lower()
    assert "0.0%" in prompt


def test_packet_temperature_coerces_and_clamps():
    assert _packet_temperature(0.8) == 0.8
    assert _packet_temperature("0.5") == 0.5
    assert _packet_temperature("hot") == 0.8
    assert _packet_temperature(None) == 0.8
    assert _packet_temperature(True) == 0.8
    assert _packet_temperature(float("nan")) == 0.8
    assert _packet_temperature(float("inf")) == 0.8
    assert _packet_temperature({"bad": 1}) == 0.8
    assert _packet_temperature(99) == 2.0
    assert _packet_temperature(-5) == 0.0
    assert _packet_temperature(0) == 0.0
