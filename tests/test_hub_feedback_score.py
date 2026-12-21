"""Regression: staff feedback must stay on the 1-5 rating scale.

The dashboard buttons submit only 1 (poor) or 5 (effective), and
``/api/analytics/summary`` averages scores ``> 0`` as a 1-5 rating, but
``submit_feedback`` stored any posted integer. A direct POST of 999 (or
a negative) skewed that average and the CSV export far off the scale
staff believe they are reading. Out-of-range scores must be rejected
before the stored row is touched; the normal 1/5 flow is unchanged.
"""
import base64
import csv
import io
import os
import pathlib
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

from hub.main import _validated_feedback_score, app

MAIN = pathlib.Path(__file__).resolve().parent.parent / "hub" / "main.py"


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def test_validated_feedback_score_keeps_scale_values():
    assert _validated_feedback_score(1) == 1
    assert _validated_feedback_score(5) == 5
    assert _validated_feedback_score(3) == 3
    assert _validated_feedback_score(5.0) == 5
    assert _validated_feedback_score(" 4 ") == 4


def test_validated_feedback_score_rejects_off_scale_and_junk():
    for bad in (0, 6, -1, 999, 2.5, float("nan"), float("inf"), True, False, None, "five", "", {"s": 1}, [5]):
        with pytest.raises(ValueError):
            _validated_feedback_score(bad)


def test_submit_feedback_routes_through_validator():
    source = MAIN.read_text(encoding="utf-8")
    assert "score = _validated_feedback_score(feedback_score)" in source
    assert "interaction.feedback_score = score" in source


def test_out_of_range_feedback_leaves_stored_score_unchanged(client):
    created = client.post(
        "/api/log_interaction",
        json={"attributes": "feedback_test", "response": "feedback pitch"},
    )
    assert created.status_code == 200
    interaction_id = created.json()["id"]

    ok = client.post(
        f"/submit_feedback/{interaction_id}", data={"feedback_score": "5"}
    )
    assert ok.status_code == 200

    rejected = client.post(
        f"/submit_feedback/{interaction_id}", data={"feedback_score": "999"}
    )
    assert rejected.status_code == 200
    assert "Error updating feedback score" in rejected.text

    export = client.get("/api/leads/export?all=true")
    assert export.status_code == 200
    rows = list(csv.DictReader(io.StringIO(export.text)))
    stored = [r for r in rows if int(r["id"]) == interaction_id]
    assert stored and int(stored[0]["feedback_score"]) == 5
