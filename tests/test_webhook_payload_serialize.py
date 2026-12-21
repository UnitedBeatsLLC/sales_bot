"""Regression: webhook dispatch must survive unserializable payloads.

``WebhookManager._send_http_request`` serialized the payload with a
bare ``json.dumps`` outside any guard, so a ``data`` value that is not
JSON-serializable (a set, a datetime, an arbitrary object) or a
non-finite float raised out of the sender. In the background dispatch
task that exception was never retrieved (the event was silently lost);
on the hub's awaited test-dispatch path it became a 500 instead of the
documented 502. Unsendable payloads must fail closed as a failed
dispatch (``False``), and valid payloads must keep their exact bytes
so the HMAC signature still matches the body.
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

from hub.webhooks import WebhookManager


def _manager(tmp_path):
    path = tmp_path / "webhooks.json"
    path.write_text(
        json.dumps({"enabled": True, "url": "https://example.invalid/hook"}),
        encoding="utf-8",
    )
    return WebhookManager(config_path=str(path))


def test_serialize_valid_payload_keeps_exact_bytes(tmp_path):
    manager = _manager(tmp_path)
    payload = {"event": "NEW_INTERACTION", "data": {"id": 7, "note": "hi"}}
    raw = manager._serialize_payload(payload)
    assert raw == json.dumps(payload).encode("utf-8")
    assert json.loads(raw) == payload


def test_serialize_rejects_non_serializable_values(tmp_path):
    manager = _manager(tmp_path)
    bad_payloads = [
        {"data": {"tags": {"a", "b"}}},
        {"data": {"at": datetime.datetime(2026, 1, 1)}},
        {"data": {"obj": object()}},
        {"data": b"raw-bytes"},
    ]
    for payload in bad_payloads:
        assert manager._serialize_payload(payload) is None


def test_serialize_rejects_non_finite_floats(tmp_path):
    manager = _manager(tmp_path)
    for bad in (float("nan"), float("inf"), float("-inf")):
        assert manager._serialize_payload({"data": {"latency": bad}}) is None


async def test_send_with_unserializable_payload_returns_false(tmp_path):
    manager = _manager(tmp_path)
    # Must return False (failed dispatch), not raise TypeError/ValueError.
    assert await manager._send_http_request({"data": {"tags": {"x"}}}) is False
    assert await manager._send_http_request({"data": {"v": float("nan")}}) is False
