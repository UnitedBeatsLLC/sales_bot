"""Regression: /ws/events requires the dashboard Basic credentials.

Every HTTP route in ``hub/main.py`` depends on ``get_current_username``,
but ``websocket_events_endpoint`` accepted any client, so anyone who
could reach the hub received the live CRM feed (attributes, pitches,
lead flags, follow-up notes) with no credentials at all. The handshake
must carry the same Basic credentials as the dashboard (browsers send
the cached origin credentials automatically); malformed headers count
as unauthorized and never raise out of the handshake.
"""
import base64
import pathlib
import types

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from hub.main import _websocket_authorized, app

MAIN_SOURCE = (
    pathlib.Path(__file__).resolve().parent.parent / "hub" / "main.py"
)


def _basic(username, password):
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return {"authorization": f"Basic {token}"}


def _socket(headers):
    return types.SimpleNamespace(headers=headers)


def test_authorized_with_dashboard_credentials(monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "operator")
    monkeypatch.setenv("ADMIN_PASS", "s3cret")
    assert _websocket_authorized(_socket(_basic("operator", "s3cret"))) is True


def test_rejects_wrong_or_missing_credentials(monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "operator")
    monkeypatch.setenv("ADMIN_PASS", "s3cret")
    assert _websocket_authorized(_socket(_basic("operator", "wrong"))) is False
    assert _websocket_authorized(_socket(_basic("intruder", "s3cret"))) is False
    assert _websocket_authorized(_socket({})) is False


def test_rejects_malformed_headers_without_raising(monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "operator")
    monkeypatch.setenv("ADMIN_PASS", "s3cret")
    no_colon = base64.b64encode(b"operatoronly").decode()
    bad_utf8 = base64.b64encode(b"\xff\xfe:x").decode()
    assert _websocket_authorized(_socket({"authorization": "Bearer abc"})) is False
    assert _websocket_authorized(_socket({"authorization": "Basic"})) is False
    assert _websocket_authorized(_socket({"authorization": "Basic !!!"})) is False
    assert _websocket_authorized(_socket({"authorization": f"Basic {no_colon}"})) is False
    assert _websocket_authorized(_socket({"authorization": f"Basic {bad_utf8}"})) is False
    assert _websocket_authorized(_socket({"authorization": None})) is False


def test_endpoint_checks_auth_before_connecting():
    source = MAIN_SOURCE.read_text(encoding="utf-8")
    endpoint = source.split('@app.websocket("/ws/events")', 1)[1]
    assert "_websocket_authorized(websocket)" in endpoint
    assert endpoint.index("_websocket_authorized") < endpoint.index("ws_manager.connect")


def test_unauthenticated_client_cannot_connect(monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "operator")
    monkeypatch.setenv("ADMIN_PASS", "s3cret")
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/events"):
                pass


def test_authenticated_client_still_receives_broadcasts(monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "operator")
    monkeypatch.setenv("ADMIN_PASS", "s3cret")
    headers = _basic("operator", "s3cret")
    with TestClient(app, headers=headers) as client:
        with client.websocket_connect("/ws/events", headers=headers) as websocket:
            post_resp = client.post(
                "/api/log_interaction",
                json={
                    "attributes": "ws auth test attributes",
                    "response": "ws auth test pitch",
                    "sales_framework": "Challenger",
                    "tts_latency_ms": 42,
                },
            )
            assert post_resp.status_code == 200
            data = websocket.receive_json()
            assert data["event"] == "NEW_INTERACTION"
            assert data["data"]["attributes"] == "ws auth test attributes"
            assert data["data"]["tts_latency_ms"] == 42
