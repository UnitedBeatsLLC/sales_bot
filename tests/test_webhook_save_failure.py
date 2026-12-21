"""Regression: a failed webhook config write must not report success.

``WebhookManager.save_config`` caught every write error, logged it, and
returned ``None``, so ``POST /api/webhooks/config`` answered
``{"status": "success"}`` and the settings form redirected as if saved
while the new config existed only in memory and vanished on restart.
The save now reports its outcome, the API answers 500, and the form
renders its error page (mirroring the other config writers).
"""
import base64
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

import hub.main
from hub.main import app
from hub.webhooks import WebhookManager


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def _unwritable_manager(tmp_path):
    # A directory where the config file should be: reading it in
    # load_config degrades to defaults, writing it always fails.
    path = tmp_path / "webhooks.json"
    path.mkdir()
    return WebhookManager(config_path=str(path)), path


def test_save_config_reports_write_failure(tmp_path):
    manager, _ = _unwritable_manager(tmp_path)
    assert manager.save_config({"enabled": True, "url": "https://example.invalid/hook"}) is False


def test_save_config_reports_write_success(tmp_path):
    path = tmp_path / "webhooks.json"
    manager = WebhookManager(config_path=str(path))
    assert manager.save_config({"enabled": True, "url": "https://example.invalid/hook"}) is True
    assert json.loads(path.read_text(encoding="utf-8"))["url"] == "https://example.invalid/hook"


def test_api_config_save_failure_is_not_success(client, monkeypatch, tmp_path):
    manager, _ = _unwritable_manager(tmp_path)
    monkeypatch.setattr(hub.main, "webhook_manager", manager)

    response = client.post(
        "/api/webhooks/config",
        json={"enabled": True, "url": "https://example.invalid/hook", "timeout_seconds": 3.0},
    )

    assert response.status_code == 500
    assert response.json()["detail"] == "Failed to save webhook configuration."


def test_form_save_failure_renders_error_not_redirect(client, monkeypatch, tmp_path):
    manager, _ = _unwritable_manager(tmp_path)
    monkeypatch.setattr(hub.main, "webhook_manager", manager)

    response = client.post(
        "/update_webhooks",
        data={"url": "https://example.invalid/hook", "timeout_seconds": "5.0"},
        follow_redirects=False,
    )

    assert response.status_code == 200
    assert "failed to save webhook configuration" in response.text
