"""Regression: malformed customer packets must not crash or garble the pitch.

Vision/Redis payloads can carry ``attributes`` as a lone string, junk
entries, or a non-numeric ``dwell_time_s``. The old helpers did
``[a.lower() for a in packet.get("attributes", [])]`` (a string became
single characters, junk raised) and ``float(packet.get("dwell_time_s"))``
unconditionally, and ``process_vlm_stream`` returned the exception text
as if it were a sales pitch. Helpers must degrade to defaults instead.
"""
from src.llm_client import (
    _packet_attributes,
    derive_customer_persona,
    derive_scarcity_and_urgency,
    generate_sales_response,
    match_promotions,
    process_vlm_stream,
)


def test_lone_string_attribute_is_one_attribute():
    assert _packet_attributes({"attributes": "navy blue windbreaker"}) == [
        "navy blue windbreaker"
    ]
    assert (
        derive_customer_persona({"attributes": "rain jacket"})["persona"]
        == "Weather-Conscious / Urban Traveler"
    )


def test_junk_attributes_are_dropped_not_raised():
    assert _packet_attributes({"attributes": ["red sneakers", None, 42, ""]}) == [
        "red sneakers",
        "42",
    ]
    assert _packet_attributes({"attributes": None}) == []
    assert _packet_attributes({"attributes": 7}) == []
    assert _packet_attributes("not a packet") == []


def test_non_numeric_dwell_and_distance_default():
    level, _ = derive_scarcity_and_urgency(
        {"dwell_time_s": "soon", "distance_m": "nearby", "proximity": "close"}
    )
    assert level == "MODERATE_URGENCY"
    assert derive_customer_persona({"attributes": [], "dwell_time_s": None})[
        "persona"
    ] == "Spontaneous Shopper"


def test_match_promotions_tolerates_malformed_inputs():
    promos = [{"trigger_type": "weather_or_apparel", "threshold": ""}, "junk", None]
    matched = match_promotions(promos, {"attributes": "rain coat"})
    assert matched == [promos[0]]
    assert match_promotions("not-a-list", {"attributes": ["coat"]}) == []
    assert match_promotions(promos, "not a packet") == []


async def test_fallback_pitch_uses_lone_string_attribute(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(
        "src.llm_client.get_system_config", lambda: (None, "True")
    )
    response = await generate_sales_response(
        "Mock prompt", {"attributes": "navy blue windbreaker"}
    )
    assert "winter coat" in response


async def test_process_vlm_stream_rejects_malformed_payloads():
    assert await process_vlm_stream("not-json{", None) == ""
    assert await process_vlm_stream("[1, 2, 3]", None) == ""
    assert await process_vlm_stream('"a string"', None) == ""
    assert await process_vlm_stream(None, None) == ""
