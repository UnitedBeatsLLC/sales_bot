"""Regression: one malformed Redis payload must not kill the funnel loop.

``process_analytics`` decoded every message with a bare ``json.loads``
and indexed ``data.get(...)`` / ``metadata.get(...)`` with no guard, so
invalid JSON, a non-object payload, or a non-dict ``metadata`` value
raised out of the listen loop and stopped all funnel tracking. Payload
decoding and strategy extraction must degrade to skip/DEFAULT instead.
"""
from src.analytics import _detection_strategy, _parse_event_payload


def test_valid_object_payload_decodes():
    assert _parse_event_payload('{"id": 7, "text": "hi"}') == {"id": 7, "text": "hi"}


def test_invalid_json_is_rejected():
    assert _parse_event_payload("not-json{") is None
    assert _parse_event_payload("") is None


def test_non_object_json_is_rejected():
    assert _parse_event_payload("[1, 2, 3]") is None
    assert _parse_event_payload('"a string"') is None
    assert _parse_event_payload("42") is None


def test_strategy_defaults_when_metadata_is_not_a_dict():
    assert _detection_strategy({"id": 1}) == "DEFAULT"
    assert _detection_strategy({"metadata": "oops"}) == "DEFAULT"
    assert _detection_strategy({"metadata": None}) == "DEFAULT"


def test_strategy_reads_nested_value():
    assert _detection_strategy({"metadata": {"strategy": "CHALLENGER"}}) == "CHALLENGER"
    assert _detection_strategy({"metadata": {}}) == "DEFAULT"
