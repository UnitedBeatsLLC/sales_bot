"""Regression: hub dashboard/API must survive a malformed webhook config.

Dispatch already coerced a hand-edited ``config/webhooks.json`` (string
``"false"`` stays off, non-list ``events`` hears none, non-finite
timeout falls back), but ``read_root`` passed the raw config to the
template, where ``'NEW_INTERACTION' in webhook_config.events`` raises
when ``events`` is null or a number, and the config JSON endpoints
returned the raw non-finite timeout. The display config must carry the
same coerced values dispatch uses, without mutating the stored config.
"""
import copy

from hub.main import _display_webhook_config
from hub.webhooks import WebhookManager, webhook_manager


def _manager(tmp_path, config):
    mgr = WebhookManager(config_path=str(tmp_path / "webhooks.json"))
    mgr.config = config
    return mgr


def test_display_config_coerces_malformed_events_and_flag(tmp_path):
    mgr = _manager(
        tmp_path,
        {"enabled": "false", "url": " https://example.com/hook ", "secret": "s3cr3t",
         "events": None, "timeout_seconds": float("nan")},
    )

    display = _display_webhook_config(mgr)

    assert display["enabled"] is False
    assert display["events"] == []
    # The exact template operation that used to raise on raw config.
    assert ("NEW_INTERACTION" in display["events"]) is False
    assert display["url"] == "https://example.com/hook"
    assert display["secret"] == "s3cr3t"
    assert display["timeout_seconds"] == 5.0


def test_display_config_lone_string_event_is_one_event(tmp_path):
    mgr = _manager(
        tmp_path,
        {"enabled": True, "url": "https://example.com", "secret": "",
         "events": "LEAD_QUALIFIED", "timeout_seconds": 2.5},
    )

    display = _display_webhook_config(mgr)

    assert display["enabled"] is True
    assert display["events"] == ["LEAD_QUALIFIED"]
    assert "LEAD_QUALIFIED" in display["events"]
    assert display["timeout_seconds"] == 2.5


def test_display_config_non_string_url_and_secret_fail_closed(tmp_path):
    mgr = _manager(
        tmp_path,
        {"enabled": 1, "url": {"bad": True}, "secret": 12345,
         "events": 42, "timeout_seconds": "inf"},
    )

    display = _display_webhook_config(mgr)

    assert display["enabled"] is True
    assert display["url"] == ""
    assert display["secret"] == ""
    assert display["events"] == []
    assert display["timeout_seconds"] == 5.0


def test_display_config_does_not_mutate_stored_config(tmp_path):
    original = {"enabled": "false", "url": None, "secret": None,
                "events": None, "timeout_seconds": float("inf")}
    mgr = _manager(tmp_path, copy.deepcopy(original))

    _display_webhook_config(mgr)

    assert mgr.config["enabled"] == "false"
    assert mgr.config["events"] is None
    assert mgr.config["timeout_seconds"] == float("inf")


def test_display_config_valid_config_passes_through(tmp_path):
    mgr = _manager(
        tmp_path,
        {"enabled": True, "url": "https://crm.example.com/api",
         "secret": "webhook-secret-123",
         "events": ["NEW_INTERACTION", "LEAD_QUALIFIED"],
         "timeout_seconds": 3.0, "max_retries": 1},
    )

    display = _display_webhook_config(mgr)

    assert display["enabled"] is True
    assert display["url"] == "https://crm.example.com/api"
    assert display["secret"] == "webhook-secret-123"
    assert display["events"] == ["NEW_INTERACTION", "LEAD_QUALIFIED"]
    assert display["timeout_seconds"] == 3.0
    assert display["max_retries"] == 1


def test_webhook_config_endpoint_returns_display_config(monkeypatch):
    from fastapi.testclient import TestClient

    from hub.main import app

    original = copy.deepcopy(webhook_manager.config)
    try:
        webhook_manager.config = {
            "enabled": "false", "url": "https://example.com",
            "secret": "x", "events": None, "timeout_seconds": float("nan"),
        }
        client = TestClient(app)
        res = client.get("/api/webhooks/config", auth=("admin", "password"))

        assert res.status_code == 200
        cfg = res.json()["config"]
        assert cfg["enabled"] is False
        assert cfg["events"] == []
        assert cfg["timeout_seconds"] == 5.0
    finally:
        webhook_manager.config = original
