"""Regression: a failed webhook save must not take effect in memory.

``WebhookManager.save_config`` applied ``config.update(new_config)``
before writing the file, so when the write failed the API/form reported
the failure (500 / error page) while dispatch immediately used the new
URL, enabled flag, and timeout until a restart. The save now rolls the
in-memory config back on failure; a successful save still applies and
persists exactly as before.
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
    return WebhookManager(config_path=str(path))


def test_failed_save_rolls_back_in_memory_config(tmp_path):
    manager = _unwritable_manager(tmp_path)
    before = dict(manager.config)

    saved = manager.save_config(
        {"enabled": True, "url": "https://example.invalid/hook", "timeout_seconds": 99}
    )

    assert saved is False
    assert manager.config == before
    assert manager._webhook_enabled() is False
    assert manager._configured_url() == ""
    assert manager._timeout_seconds() == 5.0


def test_failed_save_preserves_previously_saved_config(tmp_path):
    path = tmp_path / "webhooks.json"
    manager = WebhookManager(config_path=str(path))
    assert manager.save_config(
        {"enabled": True, "url": "https://old.example/hook", "timeout_seconds": 3.0}
    ) is True
    before = dict(manager.config)

    # Make the next write fail by replacing the file with a directory.
    path.unlink()
    path.mkdir()

    assert manager.save_config({"url": "https://new.example/hook"}) is False
    assert manager.config == before
    assert manager._configured_url() == "https://old.example/hook"


def test_successful_save_still_applies_in_memory(tmp_path):
    path = tmp_path / "webhooks.json"
    manager = WebhookManager(config_path=str(path))

    assert manager.save_config(
        {"enabled": True, "url": "https://example.invalid/hook", "timeout_seconds": 2.5}
    ) is True

    assert manager._webhook_enabled() is True
    assert manager._configured_url() == "https://example.invalid/hook"
    assert manager._timeout_seconds() == 2.5
    assert json.loads(path.read_text(encoding="utf-8"))["url"] == "https://example.invalid/hook"


def test_api_failed_save_leaves_dispatch_config_unchanged(client, monkeypatch, tmp_path):
    manager = _unwritable_manager(tmp_path)
    monkeypatch.setattr(hub.main, "webhook_manager", manager)

    response = client.post(
        "/api/webhooks/config",
        json={"enabled": True, "url": "https://example.invalid/hook", "timeout_seconds": 3.0},
    )

    assert response.status_code == 500
    assert manager._webhook_enabled() is False
    assert manager._configured_url() == ""
