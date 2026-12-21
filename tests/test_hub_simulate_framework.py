"""Regression: simulate_detection must not treat a padded/capitalized
"auto" sentinel as a framework literally named "auto".

The dashboard select sends exactly ``auto`` or a framework name, but a
direct POST can send ``" auto "`` or ``"AUTO"``. The old raw comparison
(``framework_selection == "auto"``) then skipped bandit allocation and
built bandit insights for a framework named ``auto``, so the LLM prompt
said ``Primary Framework: auto`` and no real framework was routed.
Explicit framework names keep their case; only the stripped,
case-insensitive sentinel means auto.
"""
import base64
import json
import os
import pathlib
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

import src.llm_client as llm_client
from hub.ab_engine import DEFAULT_FRAMEWORKS
from hub.main import _framework_selection_mode, app

MAIN = pathlib.Path(__file__).resolve().parent.parent / "hub" / "main.py"


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def test_auto_sentinel_is_stripped_and_case_insensitive():
    for value in ("auto", " auto ", "AUTO", " Auto\n", "\taUtO "):
        assert _framework_selection_mode(value) == "auto"


def test_explicit_framework_names_keep_case_and_strip():
    assert _framework_selection_mode("Challenger Sales Framework") == "Challenger Sales Framework"
    assert _framework_selection_mode("  Consultative Problem-Solver  ") == "Consultative Problem-Solver"
    # A framework named like the sentinel with extra text is explicit.
    assert _framework_selection_mode("auto close") == "auto close"


def test_blank_and_non_string_selections_are_empty():
    for value in ("", "   ", None, 0, 1.5, True, ["auto"], {"m": "auto"}):
        assert _framework_selection_mode(value) == ""


def test_simulate_detection_routes_through_normalizer():
    source = MAIN.read_text(encoding="utf-8")
    assert "selection_mode = _framework_selection_mode(framework_selection)" in source
    assert 'framework_selection == "auto"' not in source
    assert "framework_selection.strip()" not in source


def _capture_packet(monkeypatch):
    captured = {}

    async def fake_process_vlm_stream(data, redis_client=None):
        captured["packet"] = json.loads(data)
        return "captured pitch"

    monkeypatch.setattr(llm_client, "process_vlm_stream", fake_process_vlm_stream)
    return captured


def test_padded_auto_still_allocates_a_real_framework(client, monkeypatch):
    captured = _capture_packet(monkeypatch)
    response = client.post(
        "/simulate_detection",
        data={"attributes": "blue jacket", "framework_selection": " AUTO "},
    )
    assert response.status_code == 200
    packet = captured["packet"]
    assert packet["sales_framework"] in DEFAULT_FRAMEWORKS
    assert packet["sales_framework"] != "auto"
    assert packet["bandit_insights"]["recommended_framework"] == packet["sales_framework"]


def test_padded_explicit_framework_is_used_verbatim(client, monkeypatch):
    captured = _capture_packet(monkeypatch)
    response = client.post(
        "/simulate_detection",
        data={
            "attributes": "blue jacket",
            "framework_selection": "  Challenger Sales Framework  ",
        },
    )
    assert response.status_code == 200
    packet = captured["packet"]
    assert packet["sales_framework"] == "Challenger Sales Framework"
    assert packet["bandit_insights"]["recommended_framework"] == "Challenger Sales Framework"
