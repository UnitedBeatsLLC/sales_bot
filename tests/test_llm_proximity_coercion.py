"""Regression: non-string proximity must not classify as close/mid.

Detection packets arrive as decoded JSON, so a producer can send a
list, dict, number, bool, or None where vision sends proximity text.
``derive_scarcity_and_urgency`` did ``str(value).lower()``, so a
container repr containing "close"/"mid" (e.g. ``["close"]``) triggered
the close branches and false scarcity claims in the spoken pitch, and
the repr leaked into the directive text. Mirrors the string-only
coercion for ``proximity`` in ``format_multimodal_user_content``:
non-strings mean no proximity signal, so the numeric distance decides.
"""
from src.llm_client import _packet_proximity, derive_scarcity_and_urgency


def test_packet_proximity_accepts_only_strings():
    assert _packet_proximity(" 1.0M (Close) ") == "1.0m (close)"
    assert _packet_proximity("mid-range") == "mid-range"
    assert _packet_proximity(["close"]) == ""
    assert _packet_proximity({"zone": "close"}) == ""
    assert _packet_proximity(1.0) == ""
    assert _packet_proximity(True) == ""
    assert _packet_proximity(None) == ""


def test_container_proximity_does_not_force_close_at_far_distance():
    level, directive = derive_scarcity_and_urgency(
        {"dwell_time_s": 1.2, "proximity": ["close"], "distance_m": 3.0}
    )
    assert level == "STANDARD"
    assert "['close']" not in directive


def test_container_proximity_does_not_force_critical_scarcity():
    level, directive = derive_scarcity_and_urgency(
        {"dwell_time_s": 6.0, "proximity": {"zone": "close"}, "distance_m": 3.0}
    )
    # Long dwell alone is HIGH_URGENCY; only a real close signal (text
    # proximity or distance <= 1.2m) may reach CRITICAL_SCARCITY.
    assert level == "HIGH_URGENCY"
    assert "{'zone': 'close'}" not in directive


def test_numeric_distance_still_governs_without_text_proximity():
    level, _ = derive_scarcity_and_urgency(
        {"dwell_time_s": 1.2, "proximity": 123, "distance_m": 1.0}
    )
    assert level == "MODERATE_URGENCY"


def test_missing_and_string_proximity_unchanged():
    level, _ = derive_scarcity_and_urgency(
        {"dwell_time_s": 0.5, "distance_m": 2.0}
    )
    assert level == "MILD_SCARCITY"
    level, _ = derive_scarcity_and_urgency(
        {"dwell_time_s": 5.5, "proximity": "1.0m (close)", "distance_m": 1.0}
    )
    assert level == "CRITICAL_SCARCITY"
