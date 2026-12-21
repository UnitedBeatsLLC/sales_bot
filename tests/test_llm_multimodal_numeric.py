"""Regression: the multimodal prompt must render coerced numbers.

``format_multimodal_user_content`` interpolated the raw packet
``distance_m``/``dwell_time_s`` into the prompt header, so a vision or
Redis payload carrying ``nan``/``inf`` (Python's ``json`` accepts bare
``NaN``/``Infinity``) rendered ``distance: nanm, dwell_time: infs``
for the model, even though ``derive_scarcity_and_urgency`` and
``derive_customer_persona`` had already degraded those values safely
via ``_safe_float``. A non-string ``proximity`` likewise rendered its
Python repr. The header now renders the same coerced values.
"""
from src.llm_client import format_multimodal_user_content


def _text(packet):
    return format_multimodal_user_content(packet)[0]["text"]


def test_valid_numbers_render_unchanged():
    text = _text({"attributes": ["blue coat"], "distance_m": 1.2, "dwell_time_s": 3.5})
    assert "distance: 1.2m" in text
    assert "dwell_time: 3.5s" in text


def test_non_finite_numbers_degrade_not_render():
    text = _text(
        {
            "attributes": ["blue coat"],
            "distance_m": float("nan"),
            "dwell_time_s": float("inf"),
        }
    )
    assert "nanm" not in text.lower()
    assert "infs" not in text.lower()
    assert "distance: 1.8m" in text
    assert "dwell_time: 0.0s" in text


def test_bool_and_junk_numbers_degrade():
    text = _text({"attributes": [], "distance_m": True, "dwell_time_s": "soon"})
    assert "distance: 1.8m" in text
    assert "dwell_time: 0.0s" in text


def test_numeric_strings_still_render_as_numbers():
    text = _text({"attributes": [], "distance_m": "2.5", "dwell_time_s": "4"})
    assert "distance: 2.5m" in text
    assert "dwell_time: 4.0s" in text


def test_non_string_proximity_degrades_to_near():
    text = _text({"attributes": [], "proximity": {"close": True}})
    assert "proximity: near" in text
    assert "{'close'" not in text
