"""Regression: a malformed webhook secret must not send an empty signature.

A hand-edited ``config/webhooks.json`` can hold a number, bool, or object
where the HMAC secret is expected. ``sign_payload`` already returned
``""`` for those, but ``_send_http_request`` still set that empty string
as the ``X-Sirens-Signature`` header, so the CRM received an unsigned
dispatch that looked signed. Only a string/bytes secret may sign, and
no signature header is sent when there is no usable signature.
"""
import asyncio
import hashlib
import hmac
import json

import hub.webhooks as webhooks
from hub.webhooks import WebhookManager


def _manager(tmp_path, config):
    path = tmp_path / "webhooks.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return WebhookManager(config_path=str(path))


def test_configured_secret_rejects_non_text_values(tmp_path):
    manager = _manager(tmp_path, {"secret": "s3cr3t"})
    assert manager._configured_secret() == "s3cr3t"
    for junk in (12345, True, None, ["s3cr3t"], {"k": "v"}, 1.5):
        manager.config["secret"] = junk
        assert manager._configured_secret() == ""


def test_configured_secret_passes_bytes_through(tmp_path):
    manager = _manager(tmp_path, {})
    manager.config["secret"] = b"s3cr3t"
    assert manager._configured_secret() == b"s3cr3t"


class _FakeResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _capture_send(monkeypatch, manager, payload=None):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["req"] = req
        captured["timeout"] = timeout
        return _FakeResponse()

    monkeypatch.setattr(webhooks.urllib.request, "urlopen", fake_urlopen)
    result = asyncio.run(manager._send_http_request(payload or {"event": "TEST", "data": {}}))
    return result, captured["req"]


def test_junk_secret_sends_no_signature_header(tmp_path, monkeypatch):
    manager = _manager(
        tmp_path,
        {"enabled": True, "url": "https://example.invalid/hook", "secret": 12345},
    )
    result, req = _capture_send(monkeypatch, manager)
    assert result is True
    assert req.get_header("X-sirens-signature") is None


def test_real_secret_sends_hmac_signature_header(tmp_path, monkeypatch):
    manager = _manager(
        tmp_path,
        {"enabled": True, "url": "https://example.invalid/hook", "secret": "s3cr3t"},
    )
    payload = {"event": "TEST", "data": {"id": 1}}
    result, req = _capture_send(monkeypatch, manager, payload)
    assert result is True
    expected = hmac.new(
        b"s3cr3t", json.dumps(payload).encode("utf-8"), hashlib.sha256
    ).hexdigest()
    assert req.get_header("X-sirens-signature") == expected
