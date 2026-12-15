"""Regression: hub must report the mock-vision mode vision actually runs.

``USE_MOCK_VISION`` reaches the hub as an env string or as the raw
``config/system_config.json`` value (JSON ``true``/``false`` or
``1``/``0``). The template compares it against ``"True"``/``"False"``
and /api/status compared ``str(value).lower() == "true"``, so a
lowercase ``"true"``, ``"1"``, or a saved boolean reported Live mode
while src/vision.py (which coerces those shapes) ran mock mode.
read_root also read only the env, so after a restart it disagreed
with the saved config that vision and /api/status honour.
"""
import json

import hub.main as hub_main
from hub.main import _mock_vision_enabled, _use_mock_vision


def _point_config_at(monkeypatch, path):
    monkeypatch.setattr(hub_main, "get_config_path", lambda filename: str(path))


def test_mock_flag_accepts_config_shapes():
    assert _mock_vision_enabled(True) is True
    assert _mock_vision_enabled(False) is False
    assert _mock_vision_enabled("True") is True
    assert _mock_vision_enabled(" true ") is True
    assert _mock_vision_enabled("1") is True
    assert _mock_vision_enabled("yes") is True
    assert _mock_vision_enabled("False") is False
    assert _mock_vision_enabled("0") is False
    assert _mock_vision_enabled(1) is True
    assert _mock_vision_enabled(0) is False
    assert _mock_vision_enabled(None) is False
    assert _mock_vision_enabled(["True"]) is False


def test_env_flag_is_canonicalised_when_no_saved_config(monkeypatch, tmp_path):
    _point_config_at(monkeypatch, tmp_path / "system_config.json")
    monkeypatch.setenv("USE_MOCK_VISION", "true")
    assert _use_mock_vision() == "True"
    monkeypatch.setenv("USE_MOCK_VISION", "0")
    assert _use_mock_vision() == "False"
    monkeypatch.delenv("USE_MOCK_VISION")
    assert _use_mock_vision() == "True"


def test_saved_config_wins_over_env(monkeypatch, tmp_path):
    config_path = tmp_path / "system_config.json"
    _point_config_at(monkeypatch, config_path)
    monkeypatch.setenv("USE_MOCK_VISION", "True")
    config_path.write_text(json.dumps({"USE_MOCK_VISION": False}), encoding="utf-8")
    assert _use_mock_vision() == "False"
    config_path.write_text(json.dumps({"USE_MOCK_VISION": 1}), encoding="utf-8")
    monkeypatch.setenv("USE_MOCK_VISION", "False")
    assert _use_mock_vision() == "True"


def test_malformed_saved_config_falls_back_to_env(monkeypatch, tmp_path):
    config_path = tmp_path / "system_config.json"
    _point_config_at(monkeypatch, config_path)
    monkeypatch.setenv("USE_MOCK_VISION", "False")
    config_path.write_text(json.dumps(["not", "an", "object"]), encoding="utf-8")
    assert _use_mock_vision() == "False"
    config_path.write_text("{corrupt", encoding="utf-8")
    assert _use_mock_vision() == "False"


def test_dashboard_and_status_share_the_resolver():
    source = (hub_main.__file__)
    with open(source, encoding="utf-8") as f:
        text = f.read()
    assert text.count("_use_mock_vision()") >= 3  # definition, read_root, status
    assert 'str(use_mock_vision).lower() == "true"' not in text
