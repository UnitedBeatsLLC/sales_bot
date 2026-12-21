"""Regression: hub deletes must match the text the dashboard displayed.

``read_root`` renders tactics/constraints via ``_display_text_list`` and
items via ``_display_items``, so a hand-edited config entry stored as a
number (``42``) is shown -- and submitted by the delete form -- as the
text ``"42"``. The delete handlers compared that text against the raw
stored value (``42 != "42"``), so the click redirected with success and
the entry stayed. Matching must use the same displayed text the form
submits; entries with no display text (containers) have no delete
button and are left alone, and non-dict items stay preserved.
"""
import base64
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

import hub.main
from hub.main import _matches_displayed_entry, app


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def _patch_config_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(
        hub.main, "get_config_path", lambda filename: str(tmp_path / filename)
    )
    (tmp_path / "inventory.json").write_text(
        json.dumps({"store_name": "S", "items": [], "promotions": []})
    )


def _write_prompts(tmp_path, tactics, constraints):
    (tmp_path / "prompt_modifiers.json").write_text(
        json.dumps(
            {
                "sales_framework": "F",
                "tactics_enforced": tactics,
                "constraints": constraints,
            }
        )
    )


def _read_prompts(tmp_path):
    return json.loads((tmp_path / "prompt_modifiers.json").read_text())


def test_matches_displayed_entry_coerces_numbers_only():
    assert _matches_displayed_entry(42, "42")
    assert _matches_displayed_entry("Keep", "Keep")
    assert not _matches_displayed_entry(42, "43")
    assert not _matches_displayed_entry({"bad": 1}, "{'bad': 1}")
    assert not _matches_displayed_entry(None, "")


def test_delete_tactic_removes_numeric_entry_by_displayed_text(
    client, monkeypatch, tmp_path
):
    _patch_config_paths(monkeypatch, tmp_path)
    _write_prompts(tmp_path, [42, "Keep me", {"bad": 1}], [])

    response = client.post("/delete_tactic", data={"tactic": "42"})

    assert response.status_code == 200
    assert _read_prompts(tmp_path)["tactics_enforced"] == ["Keep me", {"bad": 1}]


def test_delete_constraint_removes_numeric_entry_by_displayed_text(
    client, monkeypatch, tmp_path
):
    _patch_config_paths(monkeypatch, tmp_path)
    _write_prompts(tmp_path, [], [7, "Keep me"])

    response = client.post("/delete_constraint", data={"constraint": "7"})

    assert response.status_code == 200
    assert _read_prompts(tmp_path)["constraints"] == ["Keep me"]


def test_add_tactic_does_not_duplicate_numeric_entry(
    client, monkeypatch, tmp_path
):
    _patch_config_paths(monkeypatch, tmp_path)
    _write_prompts(tmp_path, [42], [])

    response = client.post("/add_tactic", data={"tactic": "42"})

    assert response.status_code == 200
    assert _read_prompts(tmp_path)["tactics_enforced"] == [42]


def test_delete_item_removes_numeric_name_by_displayed_text(
    client, monkeypatch, tmp_path
):
    _patch_config_paths(monkeypatch, tmp_path)
    (tmp_path / "inventory.json").write_text(
        json.dumps(
            {
                "store_name": "S",
                "items": [
                    "legacy-string",
                    {"product_name": 42, "price_usd": 1.0},
                    {"product_name": "Keep", "price_usd": 2.0},
                ],
            }
        )
    )
    _write_prompts(tmp_path, [], [])

    response = client.post("/delete_item", data={"product_name": "42"})

    assert response.status_code == 200
    saved = json.loads((tmp_path / "inventory.json").read_text())
    assert saved["items"] == [
        "legacy-string",
        {"product_name": "Keep", "price_usd": 2.0},
    ]
