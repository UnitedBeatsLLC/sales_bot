"""Regression: hub config writers must survive malformed config shapes.

A hand-edited ``config/inventory.json`` or ``config/prompt_modifiers.json``
can hold a string/dict where the writers expect a list, or a non-object
JSON document where they expect a dict. Appending then crashed the
settings write, and filtering a string ``tactics_enforced`` silently
split it into single characters. The writers must degrade those shapes
to empty lists/dicts and repair them on save, while preserving valid
entries (including non-dict inventory entries on delete).
"""
import base64
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

import hub.main
from hub.main import _ensure_config_dict, _mutable_config_list, app


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def _patch_config_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(
        hub.main, "get_config_path", lambda filename: str(tmp_path / filename)
    )


def test_mutable_config_list_replaces_non_list_in_place():
    config = {"items": "not-a-list"}
    assert _mutable_config_list(config, "items") == []
    assert config["items"] == []


def test_mutable_config_list_keeps_valid_list_identity():
    items = [{"product_name": "A"}]
    config = {"items": items}
    assert _mutable_config_list(config, "items") is items


def test_ensure_config_dict_rejects_non_object():
    fallback = {"store_name": "", "items": []}
    assert _ensure_config_dict(["x"], fallback) == fallback
    assert _ensure_config_dict({"store_name": "S"}, fallback) == {"store_name": "S"}


def test_add_item_repairs_string_items(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    (tmp_path / "inventory.json").write_text(
        json.dumps({"store_name": "S", "items": "not-a-list"})
    )
    response = client.post(
        "/add_item",
        data={"product_name": "New Item", "price_usd": "10.0", "usps": "One"},
    )
    assert response.status_code == 200
    saved = json.loads((tmp_path / "inventory.json").read_text())
    assert saved["items"] == [
        {"product_name": "New Item", "price_usd": 10.0, "unique_selling_points": ["One"]}
    ]


def test_delete_item_preserves_non_dict_entries(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    (tmp_path / "inventory.json").write_text(
        json.dumps(
            {
                "store_name": "S",
                "items": ["legacy-string", {"product_name": "Drop"}, {"product_name": "Keep"}],
            }
        )
    )
    response = client.post("/delete_item", data={"product_name": "Drop"})
    assert response.status_code == 200
    saved = json.loads((tmp_path / "inventory.json").read_text())
    assert saved["items"] == ["legacy-string", {"product_name": "Keep"}]


def test_delete_tactic_does_not_split_string_into_chars(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    (tmp_path / "prompt_modifiers.json").write_text(
        json.dumps({"sales_framework": "F", "tactics_enforced": "Be nice"})
    )
    (tmp_path / "inventory.json").write_text(json.dumps({"store_name": "S", "items": []}))
    response = client.post("/delete_tactic", data={"tactic": "Be nice"})
    assert response.status_code == 200
    saved = json.loads((tmp_path / "prompt_modifiers.json").read_text())
    assert saved["tactics_enforced"] == []


def test_add_tactic_repairs_string_tactics(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    (tmp_path / "prompt_modifiers.json").write_text(
        json.dumps({"sales_framework": "F", "tactics_enforced": "Be nice"})
    )
    (tmp_path / "inventory.json").write_text(json.dumps({"store_name": "S", "items": []}))
    response = client.post("/add_tactic", data={"tactic": "Ask questions"})
    assert response.status_code == 200
    saved = json.loads((tmp_path / "prompt_modifiers.json").read_text())
    assert saved["tactics_enforced"] == ["Ask questions"]
