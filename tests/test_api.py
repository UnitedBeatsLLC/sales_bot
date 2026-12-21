import sys
import os
import pytest
from fastapi.testclient import TestClient
import pytest_asyncio

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

from hub.main import app

import base64
from unittest.mock import patch

@pytest.fixture(scope="module")
def client():
    auth_str = "admin:password"
    b64_auth = base64.b64encode(auth_str.encode()).decode()
    with TestClient(app, headers={"Authorization": f"Basic {b64_auth}"}) as c:
        yield c

def test_read_root(client):
    response = client.get("/")
    assert response.status_code == 200
    # Template title is "Project Sirens | Autonomous Retail Intelligence Hub"
    # (hub/templates/index.html); the old "Project Sirens - Dashboard" is gone.
    assert "Project Sirens | Autonomous Retail Intelligence Hub" in response.text

def test_update_system_config(client, monkeypatch, tmp_path):
    # Point the config writer at a temp directory (mirrors
    # test_add_item_and_settings below): this POST used to write the
    # real config/system_config.json and overwrite the process env,
    # so a test run left a fake key behind for the real kiosk/LLM to
    # pick up (the on-disk file holding this test key is that leak).
    # monkeypatch.setenv registers each var for teardown restore,
    # which also undoes the handler's direct os.environ writes.
    import hub.main

    monkeypatch.setattr(
        hub.main, "get_config_path", lambda filename: str(tmp_path / filename)
    )
    monkeypatch.setenv("OPENAI_API_KEY", "before-test")
    monkeypatch.setenv("USE_MOCK_VISION", "True")
    monkeypatch.setenv("CAMERA_INDEX", "0")

    real_config = os.path.join(
        os.path.dirname(__file__), "..", "config", "system_config.json"
    )
    real_before = None
    if os.path.exists(real_config):
        with open(real_config, "rb") as f:
            real_before = f.read()

    # Make sure we don't accidentally leak real API keys into git
    response = client.post(
        "/update_system_config",
        data={"openai_api_key": "test_mock_key_123", "use_mock_vision": "True"}
    )
    assert response.status_code == 200
    assert "test_mock_key_123" in response.text

    # The save landed in the temp file, not the real shared config.
    import json

    saved = json.loads((tmp_path / "system_config.json").read_text())
    assert saved["OPENAI_API_KEY"] == "test_mock_key_123"
    assert saved["USE_MOCK_VISION"] == "True"
    if real_before is None:
        assert not os.path.exists(real_config)
    else:
        with open(real_config, "rb") as f:
            assert f.read() == real_before

def test_simulate_detection(client, monkeypatch):
    # Make sure to mock the API key so we don't hit OpenAI in unit tests.
    # setenv (not direct assignment) so the values are restored after.
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("USE_MOCK_VISION", "True")

    response = client.post(
        "/simulate_detection",
        data={
            "attributes": "navy blue windbreaker, baseball cap",
            "system_prompt_override": "Be super nice.",
            "temperature": "1.0"
        }
    )
    assert response.status_code == 200
    # Our fallback logic triggers on "windbreaker" and returns the "winter coat" line
    assert "winter coat" in response.text
    # Simulated-pitch label in hub/templates/index.html; the old
    # "Agent Response Generated:" label no longer exists.
    assert "Generated Autonomous Pitch:" in response.text

def test_add_item_and_settings(client, monkeypatch, tmp_path):
    # Testing that the UI configuration routing handles POST requests gracefully
    # We patch get_config_path so it writes to a temporary directory instead of polluting the real files.
    import hub.main

    def mock_get_config_path(filename):
        return str(tmp_path / filename)

    monkeypatch.setattr(hub.main, "get_config_path", mock_get_config_path)

    response = client.post(
        "/update_settings",
        data={"store_name": "Integration Test Store", "sales_framework": "Aggressive Testing"}
    )
    assert response.status_code == 200

    response = client.post(
        "/add_item",
        data={"product_name": "Test Item", "price_usd": "99.99", "usps": "Point 1, Point 2"}
    )
    assert response.status_code == 200
    assert "Test Item" in response.text
    assert "99.99" in response.text

def test_log_interaction(client):
    response = client.post(
        "/api/log_interaction",
        json={"attributes": "pytest_attribute", "response": "pytest_response"}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert "id" in response.json()

    response = client.get("/")
    assert response.status_code == 200
    assert "pytest_attribute" in response.text
    assert "pytest_response" in response.text

def test_lead_tracking(client):
    # Insert a dummy interaction to track
    response = client.post(
        "/api/log_interaction",
        json={"attributes": "lead_test", "response": "lead_response"}
    )
    interaction_id = response.json()["id"]

    # Mark as lead
    response = client.post(f"/mark_lead/{interaction_id}", data={"is_lead": "True"})
    assert response.status_code == 200
    assert "Qualified Lead" in response.text

    # Update Follow-up notes
    response = client.post(f"/update_follow_up/{interaction_id}", data={"follow_up_notes": "Call them back tomorrow."})
    assert response.status_code == 200
    assert "Call them back tomorrow." in response.text


def test_server_status_and_shutdown(client):
    response = client.get("/api/status")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "Project Sirens Hub"
    assert data["version"] in ["1.1.0", "1.2.0", "1.3.0", "1.4.0", "1.5.0", "1.5.1"]
    assert "mock_vision" in data
    assert "inventory_item_count" in data
    assert "active_promotions_count" in data

    # Test shutdown endpoint with mock kill to prevent terminating pytest process
    with patch("os.kill") as mock_kill:
        response = client.post("/api/server/shutdown")
        assert response.status_code == 200
        assert response.json()["status"] == "shutting_down"


def test_ab_bandit_endpoints(client):
    """Verifies that the multi-armed bandit REST endpoints return allocation stats and dynamically select frameworks."""
    # Test allocations query
    res = client.get("/api/ab/allocations")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "success"
    assert "allocations" in data
    assert "Pattern Interrupt Cold-Open" in data["allocations"]

    # Test dynamic framework selection
    res_select = client.post("/api/ab/select_framework?method=thompson")
    assert res_select.status_code == 200
    select_data = res_select.json()
    assert select_data["status"] == "success"
    assert "selected_framework" in select_data
    assert select_data["method"] == "thompson"


def test_websocket_event_streaming(client):
    # Connect websocket client to /ws/events and verify broadcast reception
    with client.websocket_connect("/ws/events") as websocket:
        # Trigger an interaction via the REST webhook
        post_resp = client.post(
            "/api/log_interaction",
            json={
                "attributes": "red sneakers, baseball cap",
                "response": "Real-time stream test pitch.",
                "sales_framework": "Challenger",
                "tts_latency_ms": 120
            }
        )
        assert post_resp.status_code == 200

        # Receive the event over WebSocket
        data = websocket.receive_json()
        assert data["event"] == "NEW_INTERACTION"
        assert data["data"]["attributes"] == "red sneakers, baseball cap"
        assert data["data"]["response"] == "Real-time stream test pitch."
        assert data["data"]["sales_framework"] == "Challenger"
        assert data["data"]["tts_latency_ms"] == 120
