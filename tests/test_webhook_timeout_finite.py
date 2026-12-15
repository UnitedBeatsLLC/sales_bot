"""Regression: webhook writers must not store non-finite timeouts.

FastAPI/pydantic parse the form/API strings ``nan``/``inf`` into
floats without error, and ``json.dump`` then writes bare
``NaN``/``Infinity`` into ``config/webhooks.json``: strict JSON
parsers reject that file, and a negative timeout would fail every
dispatch. Readers already degrade non-finite timeouts to 5.0s; the
write itself (``WebhookManager.save_config``, the single choke point
for the hub API and form endpoints) must normalize instead of
poisoning the shared config.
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


def _manager(tmp_path):
    path = tmp_path / "webhooks.json"
    path.write_text(json.dumps({"enabled": False, "timeout_seconds": 5.0}), encoding="utf-8")
    return WebhookManager(config_path=str(path)), path


def test_save_config_normalizes_non_finite_timeout(tmp_path):
    manager, path = _manager(tmp_path)
    for bad in (float("nan"), float("inf"), float("-inf"), "nan", "inf", -3, 0, True, None, "abc"):
        manager.save_config({"timeout_seconds": bad})
        assert manager.config["timeout_seconds"] == 5.0
        text = path.read_text(encoding="utf-8")
        assert "NaN" not in text and "Infinity" not in text
        assert json.loads(text)["timeout_seconds"] == 5.0


def test_save_config_keeps_finite_timeout(tmp_path):
    manager, path = _manager(tmp_path)
    manager.save_config({"timeout_seconds": 2.5})
    assert json.loads(path.read_text(encoding="utf-8"))["timeout_seconds"] == 2.5
    manager.save_config({"timeout_seconds": "3.5"})
    assert manager.config["timeout_seconds"] == 3.5


def test_timeout_seconds_rejects_bool(tmp_path):
    manager, _ = _manager(tmp_path)
    manager.config["timeout_seconds"] = True
    assert manager._timeout_seconds() == 5.0


def test_hub_form_rejects_nan_timeout_and_leaves_valid_file(client, monkeypatch, tmp_path):
    manager, path = _manager(tmp_path)
    monkeypatch.setattr(hub.main, "webhook_manager", manager)

    response = client.post(
        "/update_webhooks",
        data={"url": "https://example.invalid/hook", "timeout_seconds": "nan"},
    )

    assert response.status_code == 200
    text = path.read_text(encoding="utf-8")
    assert "NaN" not in text
    assert json.loads(text)["timeout_seconds"] == 5.0
