"""Regression: the hub dashboard survives a database failure.

``read_root`` loaded its config sections behind guards that degrade to
an error banner, but the interaction-history, chart, framework, and
bandit queries ran unguarded, so one database hiccup (locked/corrupt
``sirens.db``, missing table on a fresh checkout) returned 500 for the
whole dashboard -- settings, inventory, and promotions included. The
legacy dashboard (``src/dashboard.py``) already guards its funnel
queries; the hub now degrades to empty history with the failure shown
in the banner, and the healthy path is unchanged.
"""
import base64

from fastapi.testclient import TestClient

from hub.database import get_db
from hub.main import app


class _BrokenSession:
    async def execute(self, *args, **kwargs):
        raise RuntimeError("database is down")

    async def rollback(self):
        pass


async def _broken_db():
    yield _BrokenSession()


def _auth_headers():
    token = base64.b64encode(b"admin:password").decode()
    return {"Authorization": f"Basic {token}"}


def test_dashboard_renders_with_database_down():
    app.dependency_overrides[get_db] = _broken_db
    try:
        with TestClient(app, headers=_auth_headers()) as client:
            response = client.get("/")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert response.status_code == 200
    assert "Project Sirens | Autonomous Retail Intelligence Hub" in response.text
    assert "Failed to load interaction history" in response.text


def test_dashboard_still_renders_history_with_healthy_database():
    with TestClient(app, headers=_auth_headers()) as client:
        post = client.post(
            "/api/log_interaction",
            json={"attributes": "db resilience attributes", "response": "db resilience pitch"},
        )
        assert post.status_code == 200
        response = client.get("/")
    assert response.status_code == 200
    assert "db resilience attributes" in response.text
    assert "Failed to load interaction history" not in response.text
