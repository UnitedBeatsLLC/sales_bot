"""Regression: hub dashboard renders malformed prompt config safely.

``hub/main.read_root`` passed ``store_name``, ``sales_framework``,
``tactics_enforced``, and ``constraints`` from the hand-editable config
files straight to the template. A dict/None/non-finite entry in the
tactics or constraints list rendered as its repr, and the delete form
then submitted that repr, which never matched the stored entry; a
container ``store_name``/``sales_framework`` rendered as a repr in the
settings inputs. The LLM side already coerces these shapes
(``src/llm_client._prompt_list``); the hub display must do the same
without mutating the stored config.
"""
import base64
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

import hub.main
from hub.main import _display_text_list, app


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def test_text_list_keeps_valid_entries_and_numbers():
    assert _display_text_list(["Be helpful", 42, 1.5]) == ["Be helpful", "42", "1.5"]


def test_text_list_lone_string_is_one_entry():
    assert _display_text_list("Be helpful") == ["Be helpful"]
    assert _display_text_list("  ") == []


def test_text_list_drops_containers_and_non_finite():
    raw = [{"rule": "x"}, ["nested"], None, True, float("nan"), float("inf"), "Keep me"]
    assert _display_text_list(raw) == ["Keep me"]
    # The stored config is not mutated.
    assert raw[0] == {"rule": "x"}
    assert raw[-1] == "Keep me"


def test_text_list_rejects_non_list_shapes():
    assert _display_text_list(None) == []
    assert _display_text_list({"tactic": "x"}) == []
    assert _display_text_list(7) == []


def test_dashboard_renders_malformed_prompt_config(client, monkeypatch, tmp_path):
    monkeypatch.setattr(
        hub.main, "get_config_path", lambda filename: str(tmp_path / filename)
    )
    (tmp_path / "inventory.json").write_text(
        json.dumps({"store_name": {"name": "bad"}, "items": [], "promotions": []})
    )
    (tmp_path / "prompt_modifiers.json").write_text(
        json.dumps(
            {
                "sales_framework": ["not", "text"],
                "tactics_enforced": [{"bad": 1}, None, "Real tactic"],
                "constraints": [["nested"], "Real constraint"],
            }
        )
    )

    response = client.get("/")

    assert response.status_code == 200
    assert "Real tactic" in response.text
    assert "Real constraint" in response.text
    assert "{&#39;bad&#39;: 1}" not in response.text
    assert "{'bad': 1}" not in response.text
    assert "[&#39;not&#39;, &#39;text&#39;]" not in response.text
