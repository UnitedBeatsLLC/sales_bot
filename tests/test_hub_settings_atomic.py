"""Regression: /update_settings must not half-save its two configs.

``update_settings`` wrote ``inventory.json`` before loading
``prompt_modifiers.json``, so a corrupt prompt file left the new store
name saved while the handler rendered its error page as if the save
had failed. Both files must be loaded and serialized before either is
opened for writing, mirroring ``WebhookManager.save_config``.
"""
import base64
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

import hub.main
from hub.main import app


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


def _patch_config_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(
        hub.main, "get_config_path", lambda filename: str(tmp_path / filename)
    )


def test_corrupt_prompt_config_leaves_inventory_untouched(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    original_inventory = {"store_name": "Original Store", "items": []}
    (tmp_path / "inventory.json").write_text(json.dumps(original_inventory))
    (tmp_path / "prompt_modifiers.json").write_text("{not json")

    response = client.post(
        "/update_settings",
        data={"store_name": "New Store", "sales_framework": "New Framework"},
    )

    assert response.status_code == 200
    assert json.loads((tmp_path / "inventory.json").read_text()) == original_inventory


def test_valid_configs_both_update(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    (tmp_path / "inventory.json").write_text(
        json.dumps({"store_name": "Old", "items": [{"product_name": "Keep"}]})
    )
    (tmp_path / "prompt_modifiers.json").write_text(
        json.dumps({"sales_framework": "OldFw", "tactics_enforced": ["T"], "constraints": []})
    )

    response = client.post(
        "/update_settings",
        data={"store_name": "New Store", "sales_framework": "New Framework"},
    )

    assert response.status_code == 200
    inv = json.loads((tmp_path / "inventory.json").read_text())
    pm = json.loads((tmp_path / "prompt_modifiers.json").read_text())
    assert inv["store_name"] == "New Store"
    assert inv["items"] == [{"product_name": "Keep"}]
    assert pm["sales_framework"] == "New Framework"
    assert pm["tactics_enforced"] == ["T"]
