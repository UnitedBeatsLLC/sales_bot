"""Regression: hub status/test-webhook must use coerced config values.

``GET /api/status`` read the raw ``OPENAI_API_KEY`` from a hand-edited
``config/system_config.json``, so a numeric/list value reported
``has_openai_key: true`` (truthiness of junk) while
``src/llm_client._config_api_key`` kept the env fallback for the same
file. ``POST /api/webhooks/test`` likewise tested the raw ``url``:
a non-string or whitespace-only URL passed its check, then
``_send_http_request`` (which uses ``_configured_url()``) found no URL
and the endpoint reported 502 delivery-failed instead of 400
not-configured. Both endpoints must follow the coercions dispatch and
the LLM already use. Dummy placeholder strings only; no real key.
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
from hub.webhooks import webhook_manager


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def _patch_config_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(
        hub.main, "get_config_path", lambda filename: str(tmp_path / filename)
    )


def _write_system_config(tmp_path, value):
    (tmp_path / "system_config.json").write_text(
        json.dumps({"OPENAI_API_KEY": value})
    )


def test_status_api_key_helper_string_only():
    assert hub.main._status_api_key("dummy-key", "fallback") == "dummy-key"
    assert hub.main._status_api_key("", "fallback") == ""
    for junk in (123, True, ["k"], {"k": "v"}, None, 1.5):
        assert hub.main._status_api_key(junk, "fallback") == "fallback", junk


def test_status_non_string_key_with_empty_env_reports_no_key(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    _write_system_config(tmp_path, 12345)
    monkeypatch.setenv("OPENAI_API_KEY", "")

    data = client.get("/api/status").json()

    assert data["has_openai_key"] is False


def test_status_list_key_with_empty_env_reports_no_key(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    _write_system_config(tmp_path, ["dummy-key"])
    monkeypatch.setenv("OPENAI_API_KEY", "")

    data = client.get("/api/status").json()

    assert data["has_openai_key"] is False


def test_status_non_string_key_falls_back_to_env(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    _write_system_config(tmp_path, 12345)
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-env-key")

    data = client.get("/api/status").json()

    assert data["has_openai_key"] is True


def test_status_string_key_reports_key_and_whitespace_does_not(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "")

    _write_system_config(tmp_path, "dummy-file-key")
    assert client.get("/api/status").json()["has_openai_key"] is True

    _write_system_config(tmp_path, "   ")
    assert client.get("/api/status").json()["has_openai_key"] is False


def test_status_empty_string_key_disables_env_key(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    _write_system_config(tmp_path, "")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-env-key")

    data = client.get("/api/status").json()

    assert data["has_openai_key"] is False


def test_webhook_test_malformed_url_is_not_configured(client, monkeypatch):
    sent = []

    async def mock_send(payload):
        sent.append(payload)
        return True

    monkeypatch.setattr(webhook_manager, "_send_http_request", mock_send)
    for junk_url in (12345, ["https://example.com/hook"], {"url": "x"}, "   ", ""):
        monkeypatch.setattr(
            webhook_manager, "config", {"enabled": True, "url": junk_url}
        )
        response = client.post("/api/webhooks/test")
        assert response.status_code == 400, junk_url
    assert sent == []


def test_webhook_test_valid_url_still_dispatches(client, monkeypatch):
    sent = []

    async def mock_send(payload):
        sent.append(payload)
        return True

    monkeypatch.setattr(webhook_manager, "_send_http_request", mock_send)
    monkeypatch.setattr(
        webhook_manager,
        "config",
        {"enabled": True, "url": "  https://example.com/hook  "},
    )

    response = client.post("/api/webhooks/test")

    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert len(sent) == 1
