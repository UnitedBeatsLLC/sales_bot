"""Regression: analytics funnel session-id extraction.

Vision packets (src/vision.py) carry the tracked-object id at the top
level, while hub/test payloads nest it under "metadata". The funnel
primary key is (session_id, node_id), so collapsing every vision
detection to session 0 overwrote distinct customers.
"""
from src.analytics import _detection_session_id


def test_nested_metadata_id_wins():
    assert _detection_session_id({"metadata": {"id": 100}, "id": 7}) == 100


def test_flat_vision_packet_id_is_used():
    packet = {"id": 42, "proximity": "1.2m (close)", "attributes": ["blue jacket"]}
    assert _detection_session_id(packet) == 42


def test_missing_id_defaults_to_zero():
    assert _detection_session_id({"attributes": []}) == 0
    assert _detection_session_id({"metadata": {}}) == 0
