"""Regression: malformed prompt-modifier shapes must not corrupt the pitch.

``construct_system_prompt`` iterated ``tactics_enforced``/``constraints``
raw, so a hand-edited ``config/prompt_modifiers.json`` holding a string
there silently split it into single-character tactics (the same shape
the hub writers already repair), and a number raised out of prompt
building and lost the whole pitch. ``load_configs`` likewise assigned a
non-object JSON document straight through, after which
``process_vlm_stream`` crashed on ``inventory.get(...)``. A lone string
is one entry; other junk degrades to no entries / default configs.
"""
import asyncio
import json

from src.llm_client import _prompt_list, construct_system_prompt, load_configs

INVENTORY = {"store_name": "Test Store", "items": []}


def test_prompt_list_keeps_valid_entries():
    assert _prompt_list(["Urgency", "Be polite"]) == ["Urgency", "Be polite"]
    assert _prompt_list(("Urgency",)) == ["Urgency"]


def test_prompt_list_lone_string_is_one_entry_not_characters():
    assert _prompt_list("Be nice") == ["Be nice"]
    assert _prompt_list("") == []
    assert "- Be nice\n" in construct_system_prompt(
        INVENTORY, {"tactics_enforced": "Be nice", "constraints": "No pressure"}
    )
    assert "- B\n" not in construct_system_prompt(
        INVENTORY, {"tactics_enforced": "Be nice"}
    )


def test_prompt_list_drops_junk_without_raising():
    assert _prompt_list(42) == []
    assert _prompt_list(None) == []
    assert _prompt_list({"a": 1}) == []
    assert _prompt_list(["Keep", None, "", 7]) == ["Keep", "7"]
    prompt = construct_system_prompt(
        INVENTORY, {"tactics_enforced": 42, "constraints": None}
    )
    assert "Test Store" in prompt


def test_load_configs_rejects_non_object_documents(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "inventory.json").write_text(json.dumps(["not", "a", "dict"]))
    (tmp_path / "config" / "prompt_modifiers.json").write_text(json.dumps("oops"))
    monkeypatch.chdir(tmp_path)
    inventory, prompt_modifiers = asyncio.run(load_configs())
    assert inventory == {"store_name": "Unknown", "items": []}
    assert prompt_modifiers["sales_framework"] == "Generic"
