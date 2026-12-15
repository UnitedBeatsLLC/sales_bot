"""Regression: a malformed webhook config must not break interaction logging.

``hub/main.log_interaction`` and ``mark_lead`` await
``webhook_manager.dispatch_event`` after the DB commit, so a hand-edited
``config/webhooks.json`` holding ``events: null`` (or a number, or a bare
string) raised/substring-matched out of dispatch and turned a saved
interaction into a 500. A non-object config document and a non-numeric
``timeout_seconds`` likewise raised instead of degrading. Config reads
must fall back to defaults / no events / 5.0s instead.
"""
import asyncio
import json

from hub.webhooks import WebhookManager


def _manager(tmp_path, config):
    path = tmp_path / "webhooks.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return WebhookManager(config_path=str(path))


def test_non_object_config_uses_defaults(tmp_path):
    manager = _manager(tmp_path, ["NEW_INTERACTION"])
    assert manager.config["enabled"] is False
    assert manager.config["events"] == ["NEW_INTERACTION", "LEAD_QUALIFIED"]
    assert manager._timeout_seconds() == 5.0


def test_events_normalization():
    manager = WebhookManager.__new__(WebhookManager)
    manager.config = {"events": "NEW_INTERACTION"}
    assert manager._configured_events() == ["NEW_INTERACTION"]
    manager.config = {"events": ["NEW_INTERACTION", None, ""]}
    assert manager._configured_events() == ["NEW_INTERACTION"]
    manager.config = {"events": None}
    assert manager._configured_events() == []
    manager.config = {"events": 42}
    assert manager._configured_events() == []


def test_dispatch_with_junk_events_returns_false_not_raise(tmp_path):
    manager = _manager(
        tmp_path,
        {"enabled": True, "url": "https://example.invalid/hook", "events": None},
    )
    assert asyncio.run(manager.dispatch_event("NEW_INTERACTION", {"id": 1})) is False


def test_dispatch_with_bare_string_event_matches_exactly(tmp_path):
    manager = _manager(
        tmp_path,
        {"enabled": True, "url": "https://example.invalid/hook", "events": "NEW_INTERACTION"},
    )
    # A substring of the lone event name must not match (the old ``in``
    # check on a bare string did substring matching and would dispatch).
    assert asyncio.run(manager.dispatch_event("NEW", {"id": 1})) is False


def test_timeout_falls_back_on_malformed_values(tmp_path):
    manager = _manager(tmp_path, {"timeout_seconds": "abc"})
    assert manager._timeout_seconds() == 5.0
    manager.config["timeout_seconds"] = None
    assert manager._timeout_seconds() == 5.0
    manager.config["timeout_seconds"] = 0
    assert manager._timeout_seconds() == 5.0
    manager.config["timeout_seconds"] = "2.5"
    assert manager._timeout_seconds() == 2.5


def test_sign_payload_rejects_non_string_secret(tmp_path):
    manager = _manager(tmp_path, {})
    assert manager.sign_payload(b"payload", 12345) == ""
    assert manager.sign_payload(b"payload", "") == ""
    assert len(manager.sign_payload(b"payload", "secret")) == 64


def test_save_config_with_bare_filename(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manager = WebhookManager(config_path="webhooks.json")
    manager.save_config({"enabled": True})
    saved = json.loads((tmp_path / "webhooks.json").read_text(encoding="utf-8"))
    assert saved["enabled"] is True
