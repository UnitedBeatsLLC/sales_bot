"""Regression: hub dashboard reads must survive malformed config shapes.

The config writers already degrade a non-object document and a non-list
field (see ``test_hub_config_shape.py``), but ``read_root`` loaded both
files in one unguarded block: a list/string ``inventory.json`` raised on
``.get``, which also skipped the prompt-modifiers load, and a string
``tactics_enforced`` was passed to the template, which iterated it into
single characters. ``/api/status`` likewise counted the characters of a
string ``items`` as items. Reads must degrade the same way writers do,
and one bad file must not blank the other.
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


def _write(tmp_path, name, payload):
    if isinstance(payload, str):
        (tmp_path / name).write_text(payload)
    else:
        (tmp_path / name).write_text(json.dumps(payload))


def test_non_object_inventory_does_not_blank_prompt_config(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    _write(tmp_path, "inventory.json", ["not", "an", "object"])
    _write(
        tmp_path,
        "prompt_modifiers.json",
        {"sales_framework": "Readable Framework", "tactics_enforced": [], "constraints": []},
    )

    response = client.get("/")

    assert response.status_code == 200
    assert "Readable Framework" in response.text


def test_non_list_fields_degrade_to_empty(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    _write(
        tmp_path,
        "inventory.json",
        {"store_name": "Shape Store", "items": "oops", "promotions": 42},
    )
    _write(
        tmp_path,
        "prompt_modifiers.json",
        {
            "sales_framework": "Shape Framework",
            "tactics_enforced": "Be nice",
            "constraints": "Be brief",
        },
    )

    response = client.get("/")

    assert response.status_code == 200
    assert "Shape Store" in response.text
    assert "Shape Framework" in response.text
    # A string tactic must not be rendered as single-character entries.
    assert "<span>B</span>" not in response.text
    assert "<span>e</span>" not in response.text


def test_corrupt_inventory_still_loads_prompt_config(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    _write(tmp_path, "inventory.json", "{not json")
    _write(
        tmp_path,
        "prompt_modifiers.json",
        {"sales_framework": "Surviving Framework", "tactics_enforced": [], "constraints": []},
    )

    response = client.get("/")

    assert response.status_code == 200
    assert "Surviving Framework" in response.text
    assert "Failed to load configurations" in response.text


def test_status_counts_only_list_items(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    _write(
        tmp_path,
        "inventory.json",
        {"store_name": "S", "items": "abcde", "promotions": [{"rule_name": "P"}]},
    )

    response = client.get("/api/status")

    assert response.status_code == 200
    data = response.json()
    assert data["inventory_item_count"] == 0
    assert data["active_promotions_count"] == 1


def test_status_non_object_inventory_counts_zero(client, monkeypatch, tmp_path):
    _patch_config_paths(monkeypatch, tmp_path)
    _write(tmp_path, "inventory.json", ["x", "y"])

    response = client.get("/api/status")

    assert response.status_code == 200
    data = response.json()
    assert data["inventory_item_count"] == 0
    assert data["active_promotions_count"] == 0
