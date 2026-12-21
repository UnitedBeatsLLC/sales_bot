"""Regression: a posted TTS latency must not poison or lose the interaction.

``POST /api/log_interaction`` stored ``tts_latency_ms`` verbatim, so a
negative value skewed the analytics-summary average below zero and an
integer past the SQLite INTEGER range raised on commit, rolling the
whole interaction back as a 500. The LLM producer already clamps its
latency to a non-negative int (``src/llm_client._parse_tts_latency_ms``);
the hub write must do the same. Valid latencies pass through unchanged.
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

from hub.main import _coerced_tts_latency_ms, app

MAIN = pathlib.Path(__file__).resolve().parent.parent / "hub" / "main.py"
SQLITE_INT_MAX = 9223372036854775807


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def test_coerced_latency_keeps_valid_values():
    assert _coerced_tts_latency_ms(0) == 0
    assert _coerced_tts_latency_ms(120) == 120
    assert _coerced_tts_latency_ms("250") == 250


def test_coerced_latency_clamps_negative_and_overflow():
    assert _coerced_tts_latency_ms(-1) == 0
    assert _coerced_tts_latency_ms(-99999) == 0
    assert _coerced_tts_latency_ms(10**30) == SQLITE_INT_MAX


def test_coerced_latency_degrades_junk_to_zero():
    for bad in (True, False, None, float("nan"), float("inf"), "abc", "", {"ms": 5}, [5]):
        assert _coerced_tts_latency_ms(bad) == 0


def test_log_interaction_routes_through_coercion():
    source = MAIN.read_text(encoding="utf-8")
    assert "tts_latency_ms=_coerced_tts_latency_ms(interaction.tts_latency_ms)" in source


def test_negative_and_huge_latencies_are_stored_clamped(client):
    for posted, expected in ((-500, 0), (10**30, SQLITE_INT_MAX)):
        created = client.post(
            "/api/log_interaction",
            json={
                "attributes": "latency_test",
                "response": "latency pitch",
                "tts_latency_ms": posted,
            },
        )
        assert created.status_code == 200
        interaction_id = created.json()["id"]

        export = client.get("/api/leads/export?all=true")
        assert export.status_code == 200
        rows = list(csv.DictReader(io.StringIO(export.text)))
        stored = [r for r in rows if int(r["id"]) == interaction_id]
        assert stored and int(stored[0]["tts_latency_ms"]) == expected
