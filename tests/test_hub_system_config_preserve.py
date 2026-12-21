"""Regression: the hub system-config save must not delete other keys.

``POST /update_system_config`` rebuilt ``config/system_config.json``
from only the three fields its form owns (OPENAI_API_KEY,
USE_MOCK_VISION, CAMERA_INDEX), so any other key an owner had placed
in that shared file was silently deleted on every settings save.
Every other hub writer loads the existing dict and overwrites only
the keys it owns; this save must do the same, without mutating the
loaded dict. A missing, corrupt, or non-object file degrades to an
empty base, matching the previous fresh-write behaviour.
"""
import json
import pathlib

from hub.main import _read_existing_system_config, _system_config_update_payload

MAIN_PY = pathlib.Path(__file__).resolve().parent.parent / "hub" / "main.py"


def test_payload_preserves_unrelated_keys_and_overwrites_owned():
    existing = {
        "OPENAI_API_KEY": "old-key",
        "USE_MOCK_VISION": "True",
        "CAMERA_INDEX": "0",
        "OWNER_NOTE": "keep me",
        "EXTRA_FLAG": 42,
    }
    payload = _system_config_update_payload(existing, "new-key", "False", "2")
    assert payload == {
        "OPENAI_API_KEY": "new-key",
        "USE_MOCK_VISION": "False",
        "CAMERA_INDEX": "2",
        "OWNER_NOTE": "keep me",
        "EXTRA_FLAG": 42,
    }
    # The loaded dict is not mutated.
    assert existing["OPENAI_API_KEY"] == "old-key"


def test_payload_non_dict_existing_degrades_to_owned_keys_only():
    payload = _system_config_update_payload(["junk"], "k", "True", "0")
    assert payload == {
        "OPENAI_API_KEY": "k",
        "USE_MOCK_VISION": "True",
        "CAMERA_INDEX": "0",
    }


def test_read_existing_system_config_shapes(tmp_path):
    good = tmp_path / "system_config.json"
    good.write_text(json.dumps({"A": 1}), encoding="utf-8")
    assert _read_existing_system_config(str(good)) == {"A": 1}

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not json", encoding="utf-8")
    assert _read_existing_system_config(str(corrupt)) == {}

    non_object = tmp_path / "list.json"
    non_object.write_text("[1, 2]", encoding="utf-8")
    assert _read_existing_system_config(str(non_object)) == {}

    assert _read_existing_system_config(str(tmp_path / "missing.json")) == {}


def test_handler_saves_through_preserving_payload():
    source = MAIN_PY.read_text(encoding="utf-8")
    handler = source[source.index('@app.post("/update_system_config")'):]
    handler = handler[: handler.index("return RedirectResponse")]
    assert "_system_config_update_payload(" in handler
    assert "_read_existing_system_config(sys_config_path)" in handler
