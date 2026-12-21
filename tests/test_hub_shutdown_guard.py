"""Regression: the shutdown endpoint must honor a patched os.kill.

``shutdown_server`` resolved ``os.kill`` inside a thread that sleeps
0.5s before firing, so a test patching ``os.kill`` had already exited
its context when the real call landed: the test process received a
genuine SIGTERM and pytest died with no summary (exit 15) after an
otherwise green run. The endpoint now captures the kill callable at
request time, so the delayed call uses the patched function.
"""
import base64
import os
import sys
import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

from hub.main import app


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def test_shutdown_delayed_kill_uses_call_time_patch(client):
    with patch("os.kill") as mock_kill:
        response = client.post("/api/server/shutdown")
        assert response.status_code == 200
        assert response.json()["status"] == "shutting_down"
        deadline = time.time() + 3.0
        while not mock_kill.called and time.time() < deadline:
            time.sleep(0.05)
    assert mock_kill.called, "delayed shutdown never used the patched os.kill"
    args, _ = mock_kill.call_args
    assert args[0] == os.getpid()
