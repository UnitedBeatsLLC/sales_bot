"""Regression: dashboard auth must not raise on non-ASCII credentials.

``secrets.compare_digest`` raises ``TypeError`` for non-ASCII strings,
so a login attempt carrying such a username/password (or an admin
credential configured with one) became a 500 instead of a clean 401 on
HTTP routes, and raised out of the WebSocket handshake instead of the
4401 close. Credentials are now compared as UTF-8 bytes.
"""
import base64

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPBasicCredentials

from hub.main import _secrets_match, _websocket_authorized, get_current_username


class _FakeWebSocket:
    def __init__(self, headers):
        self.headers = headers


def _basic_header(username, password):
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return {"authorization": f"Basic {token}"}


def test_secrets_match_handles_non_ascii_and_non_strings():
    assert _secrets_match("pässwörd", "pässwörd") is True
    assert _secrets_match("pässwörd", "password") is False
    assert _secrets_match("admin", "admin") is True
    assert _secrets_match(None, "admin") is False
    assert _secrets_match("admin", None) is False


def test_http_auth_accepts_matching_non_ascii_password(monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASS", "pässwörd")

    credentials = HTTPBasicCredentials(username="admin", password="pässwörd")

    assert get_current_username(credentials) == "admin"


def test_http_auth_rejects_wrong_non_ascii_password_with_401(monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASS", "password")

    credentials = HTTPBasicCredentials(username="admin", password="pässwörd")

    with pytest.raises(HTTPException) as excinfo:
        get_current_username(credentials)
    assert excinfo.value.status_code == 401


def test_websocket_auth_handles_non_ascii_credentials(monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASS", "pässwörd")

    assert _websocket_authorized(_FakeWebSocket(_basic_header("admin", "pässwörd"))) is True
    assert _websocket_authorized(_FakeWebSocket(_basic_header("admin", "wröng"))) is False
    assert _websocket_authorized(_FakeWebSocket({})) is False
